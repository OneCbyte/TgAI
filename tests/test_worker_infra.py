from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError
from sqlalchemy import select

import worker.publishing as publishing
from bot import handlers_chat_member
from config import settings
from db import models as m
from db import repos
from db.session import utcnow
from worker.generation import (
    _record_generation_failure,
    generate_for_channel,
    is_quiet_now,
)
from worker.publishing import _notify_chat, _send_post, publish_draft


def test_quiet_disabled():
    assert is_quiet_now({"quiet_enabled": 0}) is False


def test_quiet_same_day_window():
    info = {
        "quiet_enabled": 1,
        "quiet_from": time(9, 0),
        "quiet_to": time(18, 0),
        "timezone": "Europe/Moscow",
    }
    now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)  # 15:00 MSK
    assert is_quiet_now(info, now) is True


def test_quiet_overnight_window():
    info = {
        "quiet_enabled": 1,
        "quiet_from": time(23, 0),
        "quiet_to": time(8, 0),
        "timezone": "Europe/Moscow",
    }
    night = datetime(2026, 11, 30, 23, 0, tzinfo=timezone.utc)  # 02:00 MSK
    day = datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc)  # 12:00 MSK
    assert is_quiet_now(info, night) is True
    assert is_quiet_now(info, day) is False


@pytest.mark.asyncio
async def test_generate_for_channel_skips_when_lock_held(session_factory):
    redis = AsyncMock()
    redis.set = AsyncMock(return_value=None)
    ctx = {
        "session_factory": session_factory,
        "redis": redis,
        "llm": AsyncMock(),
        "bot": AsyncMock(),
    }
    info = {
        "channel_id": 1,
        "generate_interval_sec": 900,
        "drafts_limit": 10,
        "mode": "manual",
        "quiet_enabled": 0,
    }

    await generate_for_channel(ctx, info)

    redis.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_generate_for_channel_releases_lock(
    session_factory, make_channel
):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=940001, tg_channel_id=-100940000001
        )
        await session.commit()
        channel_id = channel.id

    redis = AsyncMock()
    redis.set = AsyncMock(return_value=True)
    ctx = {
        "session_factory": session_factory,
        "redis": redis,
        "llm": AsyncMock(),
        "bot": AsyncMock(),
    }
    info = {
        "channel_id": channel_id,
        "generate_interval_sec": 900,
        "drafts_limit": 10,
        "mode": "manual",
        "quiet_enabled": 0,
    }

    await generate_for_channel(ctx, info)

    redis.eval.assert_awaited_once()
    assert redis.eval.await_args.args[2] == f"lock:channel:{channel_id}"


@pytest.mark.asyncio
async def test_generation_failure_notified_once_at_threshold(
    session_factory, make_channel, monkeypatch
):
    monkeypatch.setattr(settings, "operator_chat_id", 555)
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=940002, tg_channel_id=-100940000002
        )
        await repos.upsert_job(session, channel.id, status="scheduled")
        await session.commit()
        channel_id = channel.id

    bot = AsyncMock()
    ctx = {"session_factory": session_factory, "bot": bot}

    for _ in range(3):
        await _record_generation_failure(ctx, channel_id, RuntimeError("boom"))

    bot.send_message.assert_awaited_once()

    async with session_factory() as session:
        job = await session.scalar(
            select(m.Job).where(m.Job.channel_id == channel_id)
        )
    assert job.consecutive_failures == 3
    assert job.last_error == "boom"
    assert job.error_notified_at is not None


@pytest.mark.asyncio
async def test_generation_failure_sets_backoff(
    session_factory, make_channel
):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=940008, tg_channel_id=-100940000008
        )
        await repos.upsert_job(session, channel.id, status="scheduled")
        await session.commit()
        channel_id = channel.id

    ctx = {"session_factory": session_factory, "bot": AsyncMock()}
    before = utcnow()
    await _record_generation_failure(ctx, channel_id, RuntimeError("boom"))

    async with session_factory() as session:
        job = await session.scalar(
            select(m.Job).where(m.Job.channel_id == channel_id)
        )
    assert job.status == "scheduled"
    assert job.consecutive_failures == 1
    assert job.next_run_at is not None
    assert job.next_run_at >= before + timedelta(seconds=30)


@pytest.mark.asyncio
async def test_publication_notifications_skip_blocked(
    session_factory, make_channel
):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=940003, tg_channel_id=-100940000003
        )
        await repos.mark_client_blocked(session, 940003)
        await session.commit()

        chats = await repos.list_publication_notification_chats(
            session,
            channel.id,
            author_client_id=channel.created_by_client_id,
            include_author=True,
        )

    assert chats == []


@pytest.mark.asyncio
async def test_notify_chat_marks_blocked(session_factory, make_channel):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=940004, tg_channel_id=-100940000004
        )
        await session.commit()
        owner_client_id = channel.created_by_client_id

    bot = AsyncMock()
    bot.send_message = AsyncMock(
        side_effect=TelegramForbiddenError(None, "Forbidden: bot was blocked")
    )
    ctx = {"session_factory": session_factory, "bot": bot}

    await _notify_chat(ctx, 940004, "text")

    async with session_factory() as session:
        blocked = await session.scalar(
            select(m.Client.is_bot_blocked).where(
                m.Client.id == owner_client_id
            )
        )
    assert blocked == 1


@pytest.mark.asyncio
async def test_publish_writes_notification_log(
    session_factory, make_channel, make_draft, mock_bot
):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=940005, tg_channel_id=-100940000005
        )
        draft = await make_draft(session, channel.id, status="approved")
        await session.commit()
        draft_id = draft.id

    ctx = {"session_factory": session_factory, "bot": mock_bot}
    await publish_draft(ctx, draft_id)

    async with session_factory() as session:
        log = await session.scalar(
            select(m.NotificationLog).where(m.NotificationLog.kind == "published")
        )
    assert log is not None
    assert log.payload["draft_id"] == draft_id


@pytest.mark.asyncio
async def test_send_retries_network_error(monkeypatch):
    monkeypatch.setattr(publishing, "RETRY_BACKOFF_SEC", (0, 0, 0))
    bot = AsyncMock()
    counter = {"n": 0}

    async def send_message(chat_id, text, parse_mode=None, **kwargs):
        counter["n"] += 1
        if counter["n"] == 1:
            raise TelegramNetworkError(None, "network")
        return SimpleNamespace(message_id=1)

    bot.send_message = AsyncMock(side_effect=send_message)
    draft = SimpleNamespace(
        id=1,
        text="post",
        image_file_ids=None,
        image_file_id=None,
        image_urls=None,
        image_url=None,
    )
    channel = SimpleNamespace(tg_channel_id=-1001)

    result = await _send_post({"bot": bot}, draft, channel, "post", "text")

    assert result.message_id == 1
    assert bot.send_message.await_count == 2


@pytest.mark.asyncio
async def test_my_chat_member_removes_channel(
    session_factory, make_channel, monkeypatch
):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=940006, tg_channel_id=-100940000006
        )
        await repos.upsert_job(session, channel.id, status="scheduled")
        await session.commit()
        channel_id = channel.id
        tg_channel_id = channel.tg_channel_id

    monkeypatch.setattr(handlers_chat_member, "session_factory", session_factory)
    bot = AsyncMock()
    event = SimpleNamespace(
        chat=SimpleNamespace(type="channel", id=tg_channel_id),
        new_chat_member=SimpleNamespace(status=ChatMemberStatus.KICKED),
    )

    await handlers_chat_member.handle_my_chat_member(event, bot)

    async with session_factory() as session:
        status = await session.scalar(
            select(m.Channel.status).where(m.Channel.id == channel_id)
        )
    assert status == "removed"
    bot.send_message.assert_awaited_once()


@pytest.mark.asyncio
async def test_recheck_reactivates_channel(
    session_factory, make_channel, monkeypatch
):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=940007, tg_channel_id=-100940000007
        )
        channel.status = "paused_no_rights"
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(handlers_chat_member, "session_factory", session_factory)
    bot = AsyncMock()
    bot.get_chat_member = AsyncMock(
        return_value=SimpleNamespace(
            status=ChatMemberStatus.ADMINISTRATOR,
            can_post_messages=True,
        )
    )
    callback = SimpleNamespace(
        data=f"recheck:{channel_id}",
        from_user=SimpleNamespace(id=940007, username=None, first_name="A"),
        message=SimpleNamespace(
            chat=SimpleNamespace(id=940007),
            edit_text=AsyncMock(),
        ),
        answer=AsyncMock(),
    )

    await handlers_chat_member.recheck_channel(callback, bot)

    async with session_factory() as session:
        status = await session.scalar(
            select(m.Channel.status).where(m.Channel.id == channel_id)
        )
    assert status == "active"

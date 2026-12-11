import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from sqlalchemy import func, select

from db import models as m
from db import repos
from worker import publishing
from worker.publishing import _send_post, publish_draft


def _ctx(session_factory, mock_bot):
    return {"session_factory": session_factory, "bot": mock_bot}


@pytest.mark.asyncio
async def test_publish_already_sent_no_resend(
    session_factory, make_channel, make_draft, mock_bot
):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=830001, tg_channel_id=-100830000001)
        draft = await make_draft(session, channel.id, status="approved")
        publication_id = await repos.create_publication_sending(session, draft.id, channel.id)
        await repos.mark_publication_sent(session, publication_id, 90001)
        await session.commit()
        draft_id = draft.id

    await publish_draft(_ctx(session_factory, mock_bot), draft_id)

    mock_bot.send_message.assert_not_awaited()
    mock_bot.send_photo.assert_not_awaited()


@pytest.mark.asyncio
async def test_publish_sending_status_skips(
    session_factory, make_channel, make_draft, mock_bot
):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=830002, tg_channel_id=-100830000002)
        draft = await make_draft(session, channel.id, status="approved")
        await repos.create_publication_sending(session, draft.id, channel.id)
        await session.commit()
        draft_id = draft.id

    await publish_draft(_ctx(session_factory, mock_bot), draft_id)

    mock_bot.send_message.assert_not_awaited()
    mock_bot.send_photo.assert_not_awaited()


@pytest.mark.asyncio
async def test_publish_forbidden_pauses_channel_and_job(
    session_factory, make_channel, make_draft, mock_bot
):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=830003, tg_channel_id=-100830000003)
        draft = await make_draft(session, channel.id, status="approved")
        await repos.upsert_job(session, channel.id, status="scheduled")
        await session.commit()
        channel_id = channel.id
        draft_id = draft.id

    calls = {"n": 0}

    async def send_message(chat_id, text, parse_mode=None, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise TelegramForbiddenError(None, "Forbidden: bot is not an admin")
        return SimpleNamespace(message_id=1)

    mock_bot.send_message = AsyncMock(side_effect=send_message)

    await publish_draft(_ctx(session_factory, mock_bot), draft_id)

    async with session_factory() as session:
        status = await session.scalar(
            select(m.Channel.status).where(m.Channel.id == channel_id)
        )
        job_status = await session.scalar(
            select(m.Job.status).where(m.Job.channel_id == channel_id)
        )
        await session.commit()
    assert status == "paused_no_rights"
    assert job_status == "paused"


@pytest.mark.asyncio
async def test_publish_chat_not_found_marks_deleted(
    session_factory, make_channel, make_draft, mock_bot
):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=830004, tg_channel_id=-100830000004)
        draft = await make_draft(session, channel.id, status="approved")
        await repos.upsert_job(session, channel.id, status="scheduled")
        await session.commit()
        channel_id = channel.id
        draft_id = draft.id

    mock_bot.send_message = AsyncMock(
        side_effect=TelegramBadRequest(None, "Bad Request: chat not found")
    )

    await publish_draft(_ctx(session_factory, mock_bot), draft_id)

    async with session_factory() as session:
        status = await session.scalar(
            select(m.Channel.status).where(m.Channel.id == channel_id)
        )
        await session.commit()
    assert status == "deleted"


@pytest.mark.asyncio
async def test_send_post_retries_once_on_flood_control(mock_bot):
    counter = {"n": 0}

    async def send_message(chat_id, text, parse_mode=None, **kwargs):
        counter["n"] += 1
        if counter["n"] == 1:
            raise TelegramRetryAfter(None, "Flood control", retry_after=0.001)
        return SimpleNamespace(message_id=7)

    mock_bot.send_message = AsyncMock(side_effect=send_message)
    draft = SimpleNamespace(
        id=1,
        text="post text",
        image_file_ids=None,
        image_file_id=None,
        image_urls=None,
        image_url=None,
    )
    channel = SimpleNamespace(tg_channel_id=-1001)

    result = await _send_post({"bot": mock_bot}, draft, channel, "post text", "text")
    assert result.message_id == 7
    assert mock_bot.send_message.await_count == 2
    kwargs = mock_bot.send_message.await_args.kwargs
    assert kwargs["link_preview_options"].is_disabled is True


@pytest.mark.asyncio
async def test_publish_uses_photo_for_short_image_draft(
    session_factory, make_channel, mock_bot
):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=830005, tg_channel_id=-100830000005)
        draft_id = await repos.create_draft(
            session,
            channel.id,
            None,
            "short",
            source="manual",
            image_file_ids=["file-1"],
        )
        await repos.set_draft_status(session, draft_id, "approved")
        await session.commit()

    await publish_draft(_ctx(session_factory, mock_bot), draft_id)

    mock_bot.send_photo.assert_awaited()
    assert mock_bot.send_photo.await_args.kwargs["caption"] == "short"


@pytest.mark.asyncio
async def test_publish_image_url_fetch_error_logs_without_traceback_and_falls_back_to_text(
    session_factory,
    make_channel,
    mock_bot,
    caplog,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=830009,
            tg_channel_id=-100830000009,
        )
        draft_id = await repos.create_draft(
            session,
            channel.id,
            None,
            "post text",
            source="manual",
            image_url="https://example.test/missing.jpg",
        )
        await repos.set_draft_status(session, draft_id, "approved")
        await session.commit()

    mock_bot.send_photo = AsyncMock(
        side_effect=TelegramBadRequest(
            None,
            "Bad Request: failed to get HTTP URL content",
        )
    )
    before = publishing.PUBLICATION_METRICS["image_url_fetch_failed"]

    with caplog.at_level(logging.WARNING, logger="worker.publishing"):
        await publish_draft(_ctx(session_factory, mock_bot), draft_id)

    async with session_factory() as session:
        draft = await repos.get_draft(session, draft_id)
    assert draft is not None
    assert draft.status == "published"
    assert mock_bot.send_message.await_count >= 1

    warnings = [
        record
        for record in caplog.records
        if "изображения публикации" in record.getMessage()
    ]
    assert warnings
    assert all(record.exc_info is None for record in warnings)
    assert "image_url_fetch_failures_total=" in warnings[-1].getMessage()
    assert (
        publishing.PUBLICATION_METRICS["image_url_fetch_failed"]
        == before + 1
    )


@pytest.mark.asyncio
async def test_publish_other_image_error_keeps_traceback(
    session_factory,
    make_channel,
    mock_bot,
    caplog,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=830010,
            tg_channel_id=-100830000010,
        )
        draft_id = await repos.create_draft(
            session,
            channel.id,
            None,
            "post text",
            source="manual",
            image_url="https://example.test/other.jpg",
        )
        await repos.set_draft_status(session, draft_id, "approved")
        await session.commit()

    mock_bot.send_photo = AsyncMock(
        side_effect=TelegramBadRequest(
            None,
            "Bad Request: wrong file identifier/HTTP URL specified",
        )
    )

    with caplog.at_level(logging.WARNING, logger="worker.publishing"):
        await publish_draft(_ctx(session_factory, mock_bot), draft_id)

    warnings = [
        record
        for record in caplog.records
        if "изображения публикации" in record.getMessage()
    ]
    assert warnings
    assert warnings[-1].exc_info is not None


@pytest.mark.asyncio
async def test_publish_long_image_draft_sends_text_then_photo(
    session_factory,
    make_channel,
    mock_bot,
):
    long_text = "Ж" * 1500
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=830007,
            tg_channel_id=-100830000007,
        )
        draft_id = await repos.create_draft(
            session,
            channel.id,
            None,
            long_text,
            source="manual",
            image_file_ids=["file-1"],
        )
        await repos.set_draft_status(session, draft_id, "approved")
        await session.commit()
        channel_tg_id = channel.tg_channel_id

    await publish_draft(_ctx(session_factory, mock_bot), draft_id)

    channel_messages = [
        call
        for call in mock_bot.send_message.await_args_list
        if call.args and call.args[0] == channel_tg_id
    ]
    assert channel_messages
    assert max(
        len(call.args[1]) for call in channel_messages
    ) > 1024
    mock_bot.send_photo.assert_awaited()
    assert mock_bot.send_photo.await_args.kwargs["caption"] is None


@pytest.mark.asyncio
async def test_publish_auto_with_bare_url_goes_to_review(
    session_factory,
    make_channel,
    make_draft,
    mock_bot,
    monkeypatch,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=830008,
            tg_channel_id=-100830000008,
            mode="auto",
        )
        draft = await make_draft(
            session,
            channel.id,
            status="approved",
            source="generated",
            text="Подробности: example.com/news",
        )
        draft.generation_meta = {"auto_approved": True}
        await session.commit()
        draft_id = draft.id

    preview = AsyncMock(return_value=None)
    monkeypatch.setattr(publishing, "fanout_draft_preview", preview)

    await publish_draft(_ctx(session_factory, mock_bot), draft_id)

    mock_bot.send_message.assert_not_awaited()
    preview.assert_awaited_once()
    async with session_factory() as session:
        draft = await repos.get_draft(session, draft_id)
        publication_count = await session.scalar(
            select(func.count(m.Publication.id)).where(
                m.Publication.draft_id == draft_id
            )
        )
    assert draft is not None
    assert draft.status == "pending"
    assert draft.generation_meta["auto_approved"] is False
    assert publication_count == 0


@pytest.mark.asyncio
async def test_publish_uses_text_without_image(
    session_factory, make_channel, make_draft, mock_bot
):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=830006, tg_channel_id=-100830000006)
        draft = await make_draft(session, channel.id, status="approved", text="just text")
        await session.commit()
        draft_id = draft.id

    await publish_draft(_ctx(session_factory, mock_bot), draft_id)

    mock_bot.send_photo.assert_not_awaited()
    assert mock_bot.send_message.await_count >= 1

import asyncio

import pytest
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from sqlalchemy import func, select
from unittest.mock import AsyncMock

from bot.previews import (
    close_draft_previews,
    delete_draft_previews,
    fanout_draft_preview,
)
from db import models as m
from db import repos


@pytest.mark.asyncio
async def test_approve_cas_second_call_false(session_factory, make_channel, make_draft):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=860001, tg_channel_id=-100860000001)
        draft = await make_draft(session, channel.id, status="pending")
        await session.commit()
        draft_id = draft.id

        first = await repos.approve_draft_cas(session, draft_id, channel.created_by_client_id)
        await session.commit()
        second = await repos.approve_draft_cas(session, draft_id, channel.created_by_client_id)
        await session.commit()

    assert first is True
    assert second is False


@pytest.mark.asyncio
async def test_approve_cas_parallel_sessions_exactly_one(
    session_factory, make_channel, make_draft
):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=860002, tg_channel_id=-100860000002)
        draft = await make_draft(session, channel.id, status="pending")
        await session.commit()
        draft_id = draft.id
        client_id = channel.created_by_client_id

    async def approve():
        async with session_factory() as session:
            result = await repos.approve_draft_cas(session, draft_id, client_id)
            await session.commit()
            return result

    results = await asyncio.gather(approve(), approve())
    assert sorted(results) == [False, True]


@pytest.mark.asyncio
async def test_reject_cas_after_approved_false(session_factory, make_channel, make_draft):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=860003, tg_channel_id=-100860000003)
        draft = await make_draft(session, channel.id, status="pending")
        await session.commit()
        draft_id = draft.id

        assert await repos.approve_draft_cas(session, draft_id, channel.created_by_client_id)
        await session.commit()
        assert not await repos.reject_draft_cas(session, draft_id, channel.created_by_client_id)
        await session.commit()


@pytest.mark.asyncio
async def test_update_draft_cas_on_approved_false_and_no_version_bump(
    session_factory, make_channel, make_draft
):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=860004, tg_channel_id=-100860000004)
        draft = await make_draft(session, channel.id, status="approved")
        await session.commit()
        draft_id = draft.id
        version_before = draft.version

        updated = await repos.update_draft_cas(session, draft_id, text="changed")
        await session.commit()

        after = await session.get(m.Draft, draft_id)
        assert updated is False
        assert after.version == version_before


@pytest.mark.asyncio
async def test_upsert_draft_preview_idempotent(session_factory, make_channel, make_draft):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=860005, tg_channel_id=-100860000005)
        draft = await make_draft(session, channel.id)
        await session.commit()

        await repos.upsert_draft_preview(session, draft.id, channel.created_by_client_id, 111, 222)
        await session.commit()
        await repos.upsert_draft_preview(session, draft.id, channel.created_by_client_id, 111, 333)
        await session.commit()

        count = await session.scalar(
            select(func.count(m.DraftPreview.id)).where(
                m.DraftPreview.draft_id == draft.id,
                m.DraftPreview.client_id == channel.created_by_client_id,
            )
        )
        preview = await repos.get_draft_preview(session, draft.id, channel.created_by_client_id)
        assert count == 1
        assert preview.message_id == 333


@pytest.mark.asyncio
async def test_fanout_only_to_notify_approvals(
    session_factory, make_channel, make_client, make_draft, mock_bot
):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=860006, tg_channel_id=-100860000006)
        muted = await make_client(session, tg_user_id=860007, tg_chat_id=860007)
        await repos.add_member(session, channel.id, muted, role="admin")
        await repos.set_member_flags(session, channel.id, muted, notify_approvals=0)
        draft = await make_draft(session, channel.id)
        await session.commit()
        draft_id = draft.id
        label = channel.title

    async with session_factory() as session:
        sent = await fanout_draft_preview(mock_bot, session, draft_id, "text", 1, label)
        await session.commit()

    assert sent == 1
    assert mock_bot.send_message.await_count == 1


@pytest.mark.asyncio
async def test_fanout_marks_blocked_on_chat_not_found(
    session_factory,
    make_channel,
    make_draft,
    mock_bot,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=860009,
            tg_channel_id=-100860000009,
        )
        draft = await make_draft(session, channel.id)
        await session.commit()
        draft_id = draft.id
        client_id = channel.created_by_client_id
        label = channel.title

    mock_bot.send_message = AsyncMock(
        side_effect=TelegramBadRequest(
            None,
            "Bad Request: chat not found",
        )
    )

    async with session_factory() as session:
        sent = await fanout_draft_preview(
            mock_bot,
            session,
            draft_id,
            "text",
            1,
            label,
        )

    async with session_factory() as session:
        blocked = await session.scalar(
            select(m.Client.is_bot_blocked).where(m.Client.id == client_id)
        )

    assert sent == 0
    assert blocked == 1


@pytest.mark.asyncio
async def test_delete_previews_removes_messages(
    session_factory,
    make_channel,
    make_draft,
    mock_bot,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=860010,
            tg_channel_id=-100860000010,
        )
        draft = await make_draft(session, channel.id)
        await repos.upsert_draft_preview(
            session,
            draft.id,
            channel.created_by_client_id,
            111,
            222,
        )
        await session.commit()
        draft_id = draft.id

    async with session_factory() as session:
        await delete_draft_previews(mock_bot, session, draft_id)
        await session.commit()

    mock_bot.delete_message.assert_awaited_once_with(
        chat_id=111,
        message_id=222,
    )


@pytest.mark.asyncio
async def test_delete_previews_swallows_telegram_errors(
    session_factory,
    make_channel,
    make_draft,
    mock_bot,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=860011,
            tg_channel_id=-100860000011,
        )
        draft = await make_draft(session, channel.id)
        await repos.upsert_draft_preview(
            session,
            draft.id,
            channel.created_by_client_id,
            111,
            222,
        )
        await session.commit()
        draft_id = draft.id

    mock_bot.delete_message = AsyncMock(
        side_effect=TelegramAPIError(None, "delete failed")
    )

    async with session_factory() as session:
        await delete_draft_previews(mock_bot, session, draft_id)
        await session.commit()

    assert mock_bot.delete_message.await_count == 1


@pytest.mark.asyncio
async def test_close_previews_swallows_telegram_errors(
    session_factory, make_channel, make_draft, mock_bot
):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=860008, tg_channel_id=-100860000008)
        draft = await make_draft(session, channel.id)
        await repos.upsert_draft_preview(session, draft.id, channel.created_by_client_id, 111, 222)
        await session.commit()
        draft_id = draft.id

    mock_bot.edit_message_reply_markup = AsyncMock(
        side_effect=TelegramAPIError(None, "edit failed")
    )

    async with session_factory() as session:
        await close_draft_previews(mock_bot, session, draft_id, "Closed")
        await session.commit()

    # No exception propagates.
    assert mock_bot.edit_message_reply_markup.await_count == 1

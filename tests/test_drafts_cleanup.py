from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, update

import worker.drafts_cleanup as cleanup_module
from db import models as m
from db import repos
from db.session import utcnow
from worker.drafts_cleanup import cleanup_drafts


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["pending", "rejected"])
async def test_cleanup_deletes_unpublished_after_seven_days_and_keeps_fresh(
    session_factory,
    make_channel,
    make_draft,
    status,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=940001,
            tg_channel_id=-100940000001,
        )
        old = await make_draft(
            session,
            channel.id,
            text="old",
            status=status,
        )
        fresh = await make_draft(
            session,
            channel.id,
            text="fresh",
            status=status,
        )
        old_id = old.id
        fresh_id = fresh.id
        await session.execute(
            update(m.Draft)
            .where(m.Draft.id == old_id)
            .values(created_at=utcnow() - timedelta(days=8))
        )
        await session.execute(
            update(m.Draft)
            .where(m.Draft.id == fresh_id)
            .values(created_at=utcnow() - timedelta(days=6, hours=23))
        )
        await session.commit()

        await cleanup_drafts(
            {"session_factory": session_factory, "bot": None}
        )

        async with session_factory() as check:
            assert await check.get(m.Draft, old_id) is None
            assert await check.get(m.Draft, fresh_id) is not None


@pytest.mark.asyncio
async def test_cleanup_deletes_published_with_publication(
    session_factory,
    make_channel,
    make_draft,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=940002,
            tg_channel_id=-100940000002,
        )
        draft = await make_draft(session, channel.id, text="published")
        draft_id = draft.id
        publication_id = await repos.create_publication_sending(
            session,
            draft_id,
            channel.id,
        )
        await repos.mark_publication_sent(session, publication_id, 940002)
        await repos.set_draft_status(session, draft_id, "published")
        await session.execute(
            update(m.Publication)
            .where(m.Publication.id == publication_id)
            .values(published_at=utcnow() - timedelta(hours=2))
        )
        await session.execute(
            update(m.Draft)
            .where(m.Draft.id == draft_id)
            .values(decided_at=utcnow() - timedelta(hours=2))
        )
        await session.commit()

        await cleanup_drafts(
            {"session_factory": session_factory, "bot": None}
        )

        async with session_factory() as check:
            assert await check.get(m.Draft, draft_id) is None
            assert await check.get(m.Publication, publication_id) is None


@pytest.mark.asyncio
async def test_cleanup_keeps_published_less_than_one_hour(
    session_factory,
    make_channel,
    make_draft,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=940006,
            tg_channel_id=-100940000006,
        )
        draft = await make_draft(
            session,
            channel.id,
            text="recent published",
            status="published",
        )
        draft_id = draft.id
        await session.execute(
            update(m.Draft)
            .where(m.Draft.id == draft_id)
            .values(decided_at=utcnow() - timedelta(minutes=30))
        )
        await session.commit()

        await cleanup_drafts(
            {"session_factory": session_factory, "bot": None}
        )

        async with session_factory() as check:
            assert await check.get(m.Draft, draft_id) is not None


@pytest.mark.asyncio
async def test_cleanup_skips_sending_publication(
    session_factory,
    make_channel,
    make_draft,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=940003,
            tg_channel_id=-100940000003,
        )
        draft = await make_draft(session, channel.id, text="sending")
        draft_id = draft.id
        await repos.create_publication_sending(session, draft_id, channel.id)
        await session.execute(
            update(m.Draft)
            .where(m.Draft.id == draft_id)
            .values(created_at=utcnow() - timedelta(days=8))
        )
        await session.commit()

        await cleanup_drafts(
            {"session_factory": session_factory, "bot": None}
        )

        async with session_factory() as check:
            assert await check.get(m.Draft, draft_id) is not None


@pytest.mark.asyncio
async def test_cleanup_alerts_operator_above_threshold_without_deleting(
    session_factory,
    make_channel,
    make_draft,
    monkeypatch,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=940004,
            tg_channel_id=-100940000004,
        )
        for index in range(3):
            await make_draft(
                session,
                channel.id,
                text=f"pending {index}",
            )
        await session.commit()
        channel_id = channel.id

    notify = AsyncMock(return_value=True)
    monkeypatch.setattr(
        cleanup_module,
        "PENDING_DRAFTS_ALERT_THRESHOLD",
        2,
    )
    monkeypatch.setattr(cleanup_module, "notify_operator", notify)
    redis = AsyncMock()
    redis.set = AsyncMock(side_effect=[True, None])

    ctx = {
        "session_factory": session_factory,
        "bot": AsyncMock(),
        "redis": redis,
    }
    await cleanup_drafts(ctx)
    await cleanup_drafts(ctx)

    notify.assert_awaited_once()
    assert "3" in notify.await_args.args[1]
    assert "порог 2" in notify.await_args.args[1]
    async with session_factory() as check:
        assert await repos.count_pending_drafts(check, channel_id) == 3


@pytest.mark.asyncio
async def test_cleanup_deletes_preview_messages(
    session_factory,
    make_channel,
    make_draft,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=940005,
            tg_channel_id=-100940000005,
        )
        draft = await make_draft(session, channel.id, text="with preview")
        draft_id = draft.id
        session.add(
            m.DraftPreview(
                draft_id=draft_id,
                client_id=channel.created_by_client_id,
                chat_id=940005,
                message_id=555,
            )
        )
        await session.execute(
            update(m.Draft)
            .where(m.Draft.id == draft_id)
            .values(created_at=utcnow() - timedelta(days=8))
        )
        await session.commit()

        bot = AsyncMock()
        await cleanup_drafts(
            {"session_factory": session_factory, "bot": bot}
        )

        async with session_factory() as check:
            assert await check.get(m.Draft, draft_id) is None
            assert await check.scalar(
                select(m.DraftPreview.id).where(
                    m.DraftPreview.draft_id == draft_id
                )
            ) is None
        bot.delete_message.assert_awaited_once_with(
            chat_id=940005,
            message_id=555,
        )

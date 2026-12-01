from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, update

from db import models as m
from db import repos
from db.session import utcnow
from worker.drafts_cleanup import cleanup_drafts


@pytest.mark.asyncio
async def test_cleanup_deletes_old_pending_and_keeps_fresh(
    session_factory,
    make_channel,
    make_draft,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=940001,
            tg_channel_id=-100940000001,
        )
        old = await make_draft(session, channel.id, text="old")
        fresh = await make_draft(session, channel.id, text="fresh")
        old_id = old.id
        fresh_id = fresh.id
        await session.execute(
            update(m.Draft)
            .where(m.Draft.id == old_id)
            .values(created_at=utcnow() - timedelta(hours=7))
        )
        await session.commit()

        await cleanup_drafts(
            {"session_factory": session_factory, "bot": None}
        )

        async with session_factory() as check:
            assert await check.get(m.Draft, old_id) is None
            assert await check.get(m.Draft, fresh_id) is not None


@pytest.mark.asyncio
async def test_cleanup_deletes_published_and_keeps_publication(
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
            publication = await check.get(m.Publication, publication_id)
            assert publication is not None
            assert publication.draft_id is None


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
            .values(created_at=utcnow() - timedelta(hours=7))
        )
        await session.commit()

        await cleanup_drafts(
            {"session_factory": session_factory, "bot": None}
        )

        async with session_factory() as check:
            assert await check.get(m.Draft, draft_id) is not None


@pytest.mark.asyncio
async def test_cleanup_enforces_pending_limit(
    session_factory,
    make_channel,
    make_draft,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=940004,
            tg_channel_id=-100940000004,
            drafts_limit=10,
        )
        first = await make_draft(session, channel.id, text="first")
        second = await make_draft(session, channel.id, text="second")
        third = await make_draft(session, channel.id, text="third")
        first_id, second_id, third_id = first.id, second.id, third.id
        await session.commit()
        await repos.save_settings(session, channel.id, drafts_limit=2)
        await session.commit()

        await cleanup_drafts(
            {"session_factory": session_factory, "bot": None}
        )

        async with session_factory() as check:
            assert await check.get(m.Draft, first_id) is None
            assert await check.get(m.Draft, second_id) is not None
            assert await check.get(m.Draft, third_id) is not None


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
                client_id=channel.client_id,
                chat_id=940005,
                message_id=555,
            )
        )
        await session.execute(
            update(m.Draft)
            .where(m.Draft.id == draft_id)
            .values(created_at=utcnow() - timedelta(hours=7))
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

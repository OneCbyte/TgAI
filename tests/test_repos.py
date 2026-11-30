from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from contracts.news import NewsItem, NewsSource
from db import models as m
from db.repos import (
    DraftLimitExceeded,
    bind_channel,
    count_pending_drafts,
    create_draft,
    create_publication_sending,
    expire_pending_drafts,
    insert_grouped_news,
    mark_publication_sent,
    pick_fresh_grouped_news,
    save_settings,
    set_channel_topics,
    set_draft_status,
    upsert_client,
    upsert_news_item,
)
from db.session import make_engine, make_session_factory, utcnow
from scripts.seed_data import seed_sources, seed_topics


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    engine = make_engine()
    session_factory = make_session_factory(engine)

    try:
        async with session_factory() as db_session:
            # notification_log references both clients and channels.
            tables_to_clear = (
                m.NotificationLog,
                m.Publication,
                m.Draft,
                m.GroupedNewsSource,
                m.GroupedNews,
                m.NewsItem,
                m.Job,
                m.ChannelTopic,
                m.ChannelSetting,
                m.Channel,
                m.Client,
            )
            for table in tables_to_clear:
                await db_session.execute(delete(table))

            await seed_sources(db_session)
            await seed_topics(db_session)
            await db_session.commit()

            try:
                yield db_session
            finally:
                await db_session.rollback()
    finally:
        await engine.dispose()


async def _create_channel(
    session: AsyncSession,
    *,
    tg_user_id: int = 10001,
    tg_channel_id: int = -100000000001,
) -> int:
    client_id = await upsert_client(
        session,
        tg_user_id=tg_user_id,
        tg_chat_id=tg_user_id,
    )
    return await bind_channel(
        session,
        client_id=client_id,
        tg_channel_id=tg_channel_id,
        username="test_channel",
        title="Test channel",
    )


async def _create_grouped_news(
    session: AsyncSession,
    fingerprint: str,
) -> int:
    grouped_news_id = await insert_grouped_news(
        session,
        topic_code="russia",
        fingerprint=fingerprint,
        title=f"Test grouped news {fingerprint}",
    )
    assert grouped_news_id is not None
    return grouped_news_id


@pytest.mark.asyncio
async def test_upsert_client_idempotent(session: AsyncSession) -> None:
    first_id = await upsert_client(
        session,
        tg_user_id=20001,
        tg_chat_id=20001,
        username="first_user",
    )
    second_id = await upsert_client(
        session,
        tg_user_id=20001,
        tg_chat_id=20001,
        username="first_user",
    )

    row_count = await session.scalar(
        select(func.count(m.Client.id)).where(m.Client.tg_user_id == 20001)
    )

    assert first_id == second_id
    assert row_count == 1


@pytest.mark.asyncio
async def test_news_dedup(session: AsyncSession) -> None:
    item = NewsItem(
        source_code=NewsSource.LENTA,
        external_id="test-doc-1",
        topic_code="russia",
        title="Test news item",
        fetched_at=utcnow(),
    )

    first_inserted = await upsert_news_item(session, item)
    second_inserted = await upsert_news_item(session, item)
    row_count = await session.scalar(
        select(func.count(m.NewsItem.id))
        .join(m.Source, m.Source.id == m.NewsItem.source_id)
        .where(
            m.Source.code == item.source_code.value,
            m.NewsItem.external_id == item.external_id,
        )
    )

    assert first_inserted is True
    assert second_inserted is False
    assert row_count == 1


@pytest.mark.asyncio
async def test_draft_limit(session: AsyncSession) -> None:
    channel_id = await _create_channel(session)
    await save_settings(session, channel_id, drafts_limit=2)

    first_grouped_news_id = await _create_grouped_news(session, "draft-limit-1")
    second_grouped_news_id = await _create_grouped_news(session, "draft-limit-2")
    third_grouped_news_id = await _create_grouped_news(session, "draft-limit-3")

    first_draft_id = await create_draft(
        session, channel_id, first_grouped_news_id, "First draft"
    )
    second_draft_id = await create_draft(
        session, channel_id, second_grouped_news_id, "Second draft"
    )

    assert first_draft_id != second_draft_id
    assert await count_pending_drafts(session, channel_id) == 2

    with pytest.raises(DraftLimitExceeded):
        await create_draft(session, channel_id, third_grouped_news_id, "Third draft")


@pytest.mark.asyncio
async def test_pick_fresh_grouped_news_skips_used(session: AsyncSession) -> None:
    channel_id = await _create_channel(session)
    await set_channel_topics(session, channel_id, ["russia"])

    first_grouped_news_id = await _create_grouped_news(session, "pick-fresh-1")
    await create_draft(session, channel_id, first_grouped_news_id, "Existing draft")

    assert await pick_fresh_grouped_news(session, channel_id) is None

    second_grouped_news_id = await _create_grouped_news(session, "pick-fresh-2")
    picked_grouped_news = await pick_fresh_grouped_news(session, channel_id)

    assert picked_grouped_news is not None
    assert picked_grouped_news.id == second_grouped_news_id


@pytest.mark.asyncio
async def test_publication_two_phase(session: AsyncSession) -> None:
    channel_id = await _create_channel(session)
    grouped_news_id = await _create_grouped_news(session, "publication-1")
    draft_id = await create_draft(session, channel_id, grouped_news_id, "Post text")

    publication_id = await create_publication_sending(
        session,
        draft_id=draft_id,
        channel_id=channel_id,
    )
    initial_status = await session.scalar(
        select(m.Publication.status).where(m.Publication.id == publication_id)
    )
    initial_posts_count = await session.scalar(
        select(m.Channel.posts_count).where(m.Channel.id == channel_id)
    )

    await mark_publication_sent(
        session,
        publication_id=publication_id,
        tg_message_id=90001,
    )

    final_status = await session.scalar(
        select(m.Publication.status).where(m.Publication.id == publication_id)
    )
    final_posts_count = await session.scalar(
        select(m.Channel.posts_count).where(m.Channel.id == channel_id)
    )

    assert initial_status == "sending"
    assert final_status == "sent"
    assert final_posts_count == (initial_posts_count or 0) + 1


@pytest.mark.asyncio
async def test_expire_pending_drafts_keeps_rejected(session: AsyncSession) -> None:
    channel_id = await _create_channel(session)
    pending_grouped_news_id = await _create_grouped_news(session, "expire-pending-1")
    rejected_grouped_news_id = await _create_grouped_news(session, "expire-rejected-1")

    pending_draft_id = await create_draft(
        session,
        channel_id,
        pending_grouped_news_id,
        "Old pending draft",
    )
    rejected_draft_id = await create_draft(
        session,
        channel_id,
        rejected_grouped_news_id,
        "Old rejected draft",
    )
    await set_draft_status(session, rejected_draft_id, "rejected")

    old_created_at = utcnow() - timedelta(hours=25)
    await session.execute(
        update(m.Draft)
        .where(m.Draft.id.in_([pending_draft_id, rejected_draft_id]))
        .values(created_at=old_created_at)
    )

    expired_count = await expire_pending_drafts(session)
    status_result = await session.execute(
        select(m.Draft.id, m.Draft.status).where(
            m.Draft.id.in_([pending_draft_id, rejected_draft_id])
        )
    )
    statuses = dict(status_result.all())

    assert expired_count == 1
    assert statuses[pending_draft_id] == "expired"
    assert statuses[rejected_draft_id] == "rejected"

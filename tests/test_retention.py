from datetime import timedelta

import pytest
from sqlalchemy import delete, func, select, update

from contracts.news import NewsItem, NewsSource
from db import models as m
from db import repos
from db.session import utcnow
from worker.cleanup import archive_expired_grouped_news


def _news_item(external_id: str = "retention-1") -> NewsItem:
    return NewsItem(
        source_code=NewsSource.LENTA,
        external_id=external_id,
        topic_code="russia",
        title="Retention news",
        snippet="Short lead",
        body="Full body",
        fetched_at=utcnow(),
    )


@pytest.mark.asyncio
async def test_news_seen_prevents_reinsert_after_grouping(session_factory):
    async with session_factory() as session:
        item = _news_item("retention-dedup-1")
        assert await repos.upsert_news_item(session, item) is True
        await session.commit()
        news_id = await session.scalar(
            select(m.NewsItem.id).where(
                m.NewsItem.external_id == "retention-dedup-1"
            )
        )
        assert news_id is not None
        await session.execute(delete(m.NewsItem).where(m.NewsItem.id == news_id))
        await session.commit()

        assert await repos.upsert_news_item(session, item) is False
        await session.commit()
        news_count = await session.scalar(
            select(func.count(m.NewsItem.id)).where(
                m.NewsItem.external_id == "retention-dedup-1"
            )
        )
        seen_count = await session.scalar(
            select(func.count(m.NewsSeen.id)).where(
                m.NewsSeen.external_id == "retention-dedup-1"
            )
        )
    assert news_count == 0
    assert seen_count == 1


@pytest.mark.asyncio
async def test_draft_consumption_blocks_regeneration_after_draft_delete(
    session_factory,
    make_channel,
    make_grouped_news,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=930001,
            tg_channel_id=-100930000001,
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        group = await make_grouped_news(session, title="Consumed group")
        draft_id = await repos.create_draft(
            session,
            channel.id,
            group.id,
            "Draft text",
        )
        await session.commit()
        assert await repos.pick_fresh_grouped_news(session, channel.id) is None

        await session.execute(delete(m.Draft).where(m.Draft.id == draft_id))
        await session.commit()
        assert await repos.pick_fresh_grouped_news(session, channel.id) is None

        consumption = await session.scalar(
            select(m.GroupedNewsConsumption).where(
                m.GroupedNewsConsumption.channel_id == channel.id,
                m.GroupedNewsConsumption.grouped_news_id == group.id,
            )
        )
        assert consumption is not None
        assert consumption.draft_id is None


@pytest.mark.asyncio
async def test_expired_group_is_buffered_for_missing_channel(
    session_factory,
    make_channel,
    make_grouped_news,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=930002,
            tg_channel_id=-100930000002,
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        group = await make_grouped_news(session, title="Buffered group")
        await repos.insert_grouped_news_source_data(
            session,
            grouped_news_id=group.id,
            news_item_id=None,
            source_id=None,
            source_name="Lenta.ru",
            title="Source title",
            body="Source body",
            url="https://example.test/source",
            published_at=None,
            position=0,
            image_urls=["https://example.test/image.jpg"],
        )
        await session.execute(
            update(m.GroupedNews)
            .where(m.GroupedNews.id == group.id)
            .values(expires_at=utcnow() - timedelta(seconds=1))
        )
        await session.commit()

        stats = await archive_expired_grouped_news(session)
        await session.commit()

        buffer = await session.scalar(select(m.GroupedNewsBuffer))
        stored_group = await session.get(m.GroupedNews, group.id)

    assert stats["expired_groups"] == 1
    assert stats["buffered_groups"] == 1
    assert stats["deleted_groups"] == 1
    assert stored_group is None
    assert buffer is not None
    assert buffer.channel_ids == [channel.id]
    assert buffer.reason == "unprocessed"
    assert buffer.sources[0]["body"] == "Source body"
    assert buffer.image_urls == ["https://example.test/image.jpg"]


@pytest.mark.asyncio
async def test_expired_group_is_not_buffered_when_channel_already_consumed(
    session_factory,
    make_channel,
    make_grouped_news,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=930003,
            tg_channel_id=-100930000003,
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        group = await make_grouped_news(session, title="Already consumed")
        await repos.insert_grouped_news_source_data(
            session,
            grouped_news_id=group.id,
            news_item_id=None,
            source_id=None,
            source_name="Lenta.ru",
            title="Source title",
            body="Source body",
            url=None,
            published_at=None,
            position=0,
        )
        draft_id = await repos.create_draft(
            session,
            channel.id,
            group.id,
            "Draft text",
        )
        await session.commit()
        await session.execute(delete(m.Draft).where(m.Draft.id == draft_id))
        await session.execute(
            update(m.GroupedNews)
            .where(m.GroupedNews.id == group.id)
            .values(expires_at=utcnow() - timedelta(seconds=1))
        )
        await session.commit()

        stats = await archive_expired_grouped_news(session)
        await session.commit()

        buffer_count = await session.scalar(
            select(func.count(m.GroupedNewsBuffer.id))
        )
        stored_group = await session.get(m.GroupedNews, group.id)

    assert stats["buffered_groups"] == 0
    assert buffer_count == 0
    assert stored_group is None

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import update

from contracts.news import NewsItem
from db import models as m
from db import repos
from db.session import utcnow


async def _add_item(
    session,
    external_id: str,
    *,
    fetched_at=None,
) -> None:
    item = NewsItem(
        source_code="lenta",
        external_id=external_id,
        topic_code="russia",
        title=f"News {external_id}",
        fetched_at=fetched_at or utcnow(),
    )
    assert await repos.upsert_news_item(session, item) is True


@pytest.mark.asyncio
async def test_grouping_trigger_by_size(session_factory):
    async with session_factory() as session:
        for index in range(repos.GROUPING_TRIGGER_N - 1):
            await _add_item(session, f"trigger-size-{index}")
        await session.commit()
        assert await repos.grouping_is_due(session) is False

        await _add_item(
            session,
            f"trigger-size-{repos.GROUPING_TRIGGER_N - 1}",
        )
        await session.commit()
        assert await repos.grouping_is_due(session) is True


@pytest.mark.asyncio
async def test_grouping_trigger_by_max_wait(session_factory):
    async with session_factory() as session:
        await _add_item(
            session,
            "trigger-wait",
            fetched_at=utcnow()
            - timedelta(seconds=repos.GROUPING_MAX_WAIT_SEC + 1),
        )
        await session.commit()

        assert await repos.grouping_is_due(session) is True


@pytest.mark.asyncio
async def test_grouping_trigger_waits_for_recent_small_pool(session_factory):
    async with session_factory() as session:
        await _add_item(
            session,
            "trigger-recent",
            fetched_at=utcnow() - timedelta(minutes=1),
        )
        await session.commit()

        assert await repos.grouping_is_due(session) is False


@pytest.mark.asyncio
async def test_grouping_batch_is_limited_and_oldest_first(session_factory):
    base = utcnow()
    async with session_factory() as session:
        for index in range(65):
            await _add_item(
                session,
                f"batch-{index:02d}",
                fetched_at=base + timedelta(seconds=index),
            )
        await session.commit()

        items = await repos.get_new_items(
            session,
            limit=repos.GROUPING_MAX_ITEMS,
        )

    assert len(items) == repos.GROUPING_MAX_ITEMS
    assert items[0].external_id == "batch-00"
    assert items[-1].external_id == "batch-59"


@pytest.mark.asyncio
async def test_grouped_news_ttl_and_candidate_window(session_factory):
    async with session_factory() as session:
        fingerprint = uuid4().hex + uuid4().hex
        grouped_news_id = await repos.insert_grouped_news(
            session,
            "all",
            fingerprint,
            title="TTL group",
        )
        assert grouped_news_id is not None
        await session.commit()

        group = await session.get(m.GroupedNews, grouped_news_id)
        assert group is not None
        ttl = group.expires_at - group.created_at
        assert timedelta(hours=11, minutes=59) <= ttl <= timedelta(hours=12, minutes=1)

        fresh = await repos.get_recent_grouped_news(session)
        assert grouped_news_id in [item.id for item in fresh]

        await session.execute(
            update(m.GroupedNews)
            .where(m.GroupedNews.id == grouped_news_id)
            .values(
                created_at=utcnow() - timedelta(hours=13),
                expires_at=utcnow() + timedelta(hours=12),
            )
        )
        await session.commit()

        old = await repos.get_recent_grouped_news(session)
        assert grouped_news_id not in [item.id for item in old]

        await repos.extend_grouped_news_expiry(session, grouped_news_id)
        await session.commit()
        extended = await session.get(m.GroupedNews, grouped_news_id)
        assert extended is not None
        assert extended.expires_at > utcnow() + timedelta(hours=11)

import json
import uuid

import pytest
from sqlalchemy import func, select

from contracts.news import NewsItem
from db import models as m
from db import repos
from db.session import utcnow
from split.grouping import GroupingSplitter


class FakeGroupingLLM:
    def __init__(self, item_id: int, title: str = "Событие") -> None:
        self.response = json.dumps(
            {
                "groups": [
                    {
                        "existing_grouped_news_id": None,
                        "title": title,
                        "news_item_ids": [item_id],
                    }
                ]
            },
            ensure_ascii=False,
        )

    async def chat(self, messages, **kwargs):
        return self.response


async def _add_news(
    session,
    *,
    source_code: str,
    external_id: str,
    topic_code: str | None,
) -> int:
    item = NewsItem(
        source_code=source_code,
        external_id=external_id,
        topic_code=topic_code,
        title=f"Title {external_id}",
        fetched_at=utcnow(),
    )
    assert await repos.upsert_news_item(session, item) is True
    news_id = await session.scalar(
        select(m.NewsItem.id).where(
            m.NewsItem.source_id
            == select(m.Source.id).where(m.Source.code == source_code).scalar_subquery(),
            m.NewsItem.external_id == external_id,
        )
    )
    assert news_id is not None
    return news_id


async def _topic_id(session, code: str) -> int:
    topic_id = await session.scalar(
        select(m.Topic.id).where(m.Topic.code == code)
    )
    assert topic_id is not None
    return topic_id


@pytest.mark.asyncio
async def test_site_group_inherits_broad_topic(session_factory):
    async with session_factory() as session:
        item_id = await _add_news(
            session,
            source_code="lenta",
            external_id="broad-site-1",
            topic_code="russia",
        )
        await session.commit()
        expected_topic_id = await _topic_id(session, "russia")

    split = GroupingSplitter(
        session_factory,
        FakeGroupingLLM(item_id),
        parsers={},
    )
    assert await split.cluster() == 1

    async with session_factory() as session:
        group_id = await session.scalar(select(m.GroupedNews.id))
        rows = list(
            (
                await session.scalars(
                    select(m.GroupedNewsTopic).where(
                        m.GroupedNewsTopic.grouped_news_id == group_id
                    )
                )
            ).all()
        )

    assert len(rows) == 1
    assert rows[0].topic_id == expected_topic_id
    assert rows[0].method == "inherited_from_site"


@pytest.mark.asyncio
async def test_telegram_group_gets_no_broad_topics(session_factory):
    code = f"tg_broad_{uuid.uuid4().hex[:10]}"
    async with session_factory() as session:
        session.add(
            m.Source(
                code=code,
                kind="telegram",
                is_enabled=1,
                poll_interval_sec=120,
            )
        )
        await session.flush()
        item_id = await _add_news(
            session,
            source_code=code,
            external_id="broad-tg-1",
            topic_code=None,
        )
        await session.commit()

    split = GroupingSplitter(
        session_factory,
        FakeGroupingLLM(item_id),
        parsers={},
    )
    assert await split.cluster() == 1

    async with session_factory() as session:
        count = await session.scalar(
            select(func.count(m.GroupedNewsTopic.id))
        )

    assert count == 0


@pytest.mark.asyncio
async def test_site_group_does_not_inherit_all_topic(session_factory):
    async with session_factory() as session:
        item_id = await _add_news(
            session,
            source_code="lenta",
            external_id="broad-all-1",
            topic_code="all",
        )
        await session.commit()

    split = GroupingSplitter(
        session_factory,
        FakeGroupingLLM(item_id),
        parsers={},
    )
    assert await split.cluster() == 1

    async with session_factory() as session:
        count = await session.scalar(
            select(func.count(m.GroupedNewsTopic.id))
        )

    assert count == 0

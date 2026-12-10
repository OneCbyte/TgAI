import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select, update

from contracts.news import NewsItem
from db import models as m
from db import repos
from db.session import utcnow
from split.grouping import GroupingSplitter
from worker.cleanup import cleanup_expired_grouped_news
from worker.main import cleanup_ttl


class FakeGroupingLLM:
    def __init__(self, response: str) -> None:
        self.response = response

    async def chat(self, messages, **kwargs):
        return self.response


def _response(groups: list[dict]) -> str:
    return json.dumps({"groups": groups}, ensure_ascii=False)


async def _add_news(
    session,
    *,
    external_id: str,
    published_at: datetime | None,
    snippet: str,
    url: str,
) -> int:
    item = NewsItem(
        source_code="lenta",
        external_id=external_id,
        topic_code="russia",
        title=f"Title {external_id}",
        snippet=snippet,
        url=url,
        published_at=published_at,
        fetched_at=utcnow(),
    )
    assert await repos.upsert_news_item(session, item) is True
    news_id = await session.scalar(
        select(m.NewsItem.id).where(
            m.NewsItem.external_id == external_id
        )
    )
    assert news_id is not None
    return news_id


@pytest.mark.asyncio
async def test_new_group_writes_event_history_with_earliest_anchor(
    session_factory,
):
    async with session_factory() as session:
        later_id = await _add_news(
            session,
            external_id="history-later",
            published_at=datetime(2026, 1, 1, 12, 0),
            snippet="later snippet",
            url="https://example.test/later",
        )
        earlier_id = await _add_news(
            session,
            external_id="history-earlier",
            published_at=datetime(2026, 1, 1, 10, 0),
            snippet="earlier snippet",
            url="https://example.test/earlier",
        )
        await session.commit()
        source_id = await session.scalar(
            select(m.Source.id).where(m.Source.code == "lenta")
        )

    llm = FakeGroupingLLM(
        _response(
            [
                {
                    "existing_grouped_news_id": None,
                    "title": "Историческое событие",
                    "news_item_ids": [later_id, earlier_id],
                }
            ]
        )
    )
    assert await GroupingSplitter(
        session_factory,
        llm,
        parsers={},
    ).cluster() == 1

    async with session_factory() as session:
        history = await session.scalar(select(m.EventHistory))
        group = await session.scalar(select(m.GroupedNews))

    assert history is not None
    assert group is not None
    assert history.grouped_news_id == group.id
    assert history.anchor_key == f"{source_id}:history-earlier"
    assert history.title == "Историческое событие"
    assert history.snippet == "earlier snippet"
    assert history.url == "https://example.test/earlier"
    assert history.origin == "grouping"
    assert history.embedding is None
    assert history.embedding_model is None
    assert history.expires_at > utcnow() + timedelta(days=13)


@pytest.mark.asyncio
async def test_existing_group_does_not_duplicate_event_history(
    session_factory,
):
    async with session_factory() as session:
        first_id = await _add_news(
            session,
            external_id="history-existing-1",
            published_at=datetime(2026, 1, 1, 10, 0),
            snippet="first",
            url="https://example.test/first",
        )
        await session.commit()

    first_llm = FakeGroupingLLM(
        _response(
            [
                {
                    "existing_grouped_news_id": None,
                    "title": "Существующее событие",
                    "news_item_ids": [first_id],
                }
            ]
        )
    )
    split = GroupingSplitter(session_factory, first_llm, parsers={})
    assert await split.cluster() == 1

    async with session_factory() as session:
        group_id = await session.scalar(select(m.GroupedNews.id))
        second_id = await _add_news(
            session,
            external_id="history-existing-2",
            published_at=datetime(2026, 1, 1, 11, 0),
            snippet="second",
            url="https://example.test/second",
        )
        await session.commit()

    second_llm = FakeGroupingLLM(
        _response(
            [
                {
                    "existing_grouped_news_id": group_id,
                    "title": "Существующее событие",
                    "news_item_ids": [second_id],
                }
            ]
        )
    )
    assert await GroupingSplitter(
        session_factory,
        second_llm,
        parsers={},
    ).cluster() == 1

    async with session_factory() as session:
        count = await session.scalar(select(func.count(m.EventHistory.id)))

    assert count == 1


@pytest.mark.asyncio
async def test_event_history_survives_group_deletion(
    session_factory,
    make_grouped_news,
):
    async with session_factory() as session:
        group = await make_grouped_news(session, title="Survives deletion")
        await repos.insert_event_history(
            session,
            grouped_news_id=group.id,
            anchor_key="1:survives",
            title="Survives deletion",
        )
        await session.execute(
            update(m.GroupedNews)
            .where(m.GroupedNews.id == group.id)
            .values(expires_at=utcnow() - timedelta(seconds=1))
        )
        await session.commit()

        await cleanup_expired_grouped_news(session)
        await session.commit()

        stored_group = await session.get(m.GroupedNews, group.id)
        history = await session.scalar(select(m.EventHistory))

    assert stored_group is None
    assert history is not None
    assert history.grouped_news_id == group.id


@pytest.mark.asyncio
async def test_cleanup_removes_expired_event_history(session_factory):
    async with session_factory() as session:
        await repos.insert_event_history(
            session,
            grouped_news_id=999999,
            anchor_key="1:expired-history",
            title="Expired history",
            created_at=utcnow() - timedelta(days=15),
        )
        await session.commit()

    await cleanup_ttl({"session_factory": session_factory})

    async with session_factory() as session:
        count = await session.scalar(select(func.count(m.EventHistory.id)))

    assert count == 0

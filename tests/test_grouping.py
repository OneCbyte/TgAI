import json

import pytest
from sqlalchemy import select

from contracts.news import NewsItem, NewsSource
from db import models as m
from db import repos
from db.session import utcnow
from split.grouping import GroupingSplitter, GroupingValidationError


class FakeGroupingLLM:
    def __init__(self, response: str):
        self.response = response
        self.messages = []

    async def chat(self, messages, **kwargs):
        self.messages = messages
        return self.response


async def _add_item(session, external_id: str, title: str = "Same event") -> int:
    item = NewsItem(
        source_code=NewsSource.LENTA,
        external_id=external_id,
        topic_code="russia",
        title=title,
        snippet="Short lead",
        body="Full body text",
        fetched_at=utcnow(),
    )
    assert await repos.upsert_news_item(session, item) is True
    return await session.scalar(
        select(m.NewsItem.id).where(m.NewsItem.external_id == external_id)
    )


@pytest.mark.asyncio
async def test_grouping_creates_group_and_copies_sources(session_factory):
    async with session_factory() as session:
        first_id = await _add_item(session, "group-1")
        second_id = await _add_item(session, "group-2")
        await session.commit()

    response = json.dumps(
        {
            "groups": [
                {
                    "existing_grouped_news_id": None,
                    "title": "Same event",
                    "news_item_ids": [first_id, second_id],
                }
            ]
        }
    )
    llm = FakeGroupingLLM(response)
    split = GroupingSplitter(session_factory, llm, parsers={})

    assert await split.cluster("russia") == 1

    async with session_factory() as session:
        group = await session.scalar(select(m.GroupedNews))
        sources = list(
            (
                await session.scalars(
                    select(m.GroupedNewsSource).order_by(
                        m.GroupedNewsSource.position
                    )
                )
            ).all()
        )
        items = list(
            (
                await session.scalars(
                    select(m.NewsItem).where(
                        m.NewsItem.id.in_([first_id, second_id])
                    )
                )
            ).all()
        )

    assert group is not None
    assert group.title == "Same event"
    assert len(sources) == 2
    assert [source.source_name for source in sources] == ["Lenta.ru", "Lenta.ru"]
    assert sources[0].body == "Full body text"
    assert all(item.status == "grouped" for item in items)
    assert all(item.grouped_news_id == group.id for item in items)


@pytest.mark.asyncio
async def test_grouping_appends_to_existing_group(session_factory):
    async with session_factory() as session:
        first_id = await _add_item(session, "group-existing-1")
        await session.commit()

    first_response = json.dumps(
        {
            "groups": [
                {
                    "existing_grouped_news_id": None,
                    "title": "Existing event",
                    "news_item_ids": [first_id],
                }
            ]
        }
    )
    split = GroupingSplitter(
        session_factory,
        FakeGroupingLLM(first_response),
        parsers={},
    )
    assert await split.cluster("russia") == 1
    async with session_factory() as session:
        group_id = await session.scalar(select(m.GroupedNews.id))
        second_item_id = await _add_item(session, "group-existing-2")
        await session.commit()

    second_response = json.dumps(
        {
            "groups": [
                {
                    "existing_grouped_news_id": group_id,
                    "title": "Existing event",
                    "news_item_ids": [second_item_id],
                }
            ]
        }
    )
    split = GroupingSplitter(
        session_factory,
        FakeGroupingLLM(second_response),
        parsers={},
    )
    assert await split.cluster("russia") == 1

    async with session_factory() as session:
        sources = list(
            (
                await session.scalars(
                    select(m.GroupedNewsSource).where(
                        m.GroupedNewsSource.grouped_news_id == group_id
                    )
                )
            ).all()
        )
        group_count = await session.scalar(
            select(m.GroupedNews.id).where(m.GroupedNews.id == group_id)
        )
    assert group_count == group_id
    assert len(sources) == 2
    assert sorted(source.position for source in sources) == [0, 1]


@pytest.mark.asyncio
async def test_grouping_rejects_missing_items(session_factory):
    async with session_factory() as session:
        await _add_item(session, "group-missing-1")
        await session.commit()

    split = GroupingSplitter(
        session_factory,
        FakeGroupingLLM('{"groups": []}'),
        parsers={},
    )

    with pytest.raises(GroupingValidationError):
        await split.cluster("russia")

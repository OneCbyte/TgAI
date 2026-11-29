import pytest

from contracts.news import NewsItem, NewsSource
from db import repos
from db.session import utcnow
from split.dev import DevSplit


class FakeParser:
    def __init__(self, items=None):
        self.calls = []
        self.items = items or []

    async def get_news(self, topic_code, rubric_code="0", size=None, query=""):
        self.calls.append((topic_code, rubric_code))
        return list(self.items)


def _news_item(topic_code, external_id):
    return NewsItem(
        source_code=NewsSource.LENTA,
        external_id=external_id,
        topic_code=topic_code,
        title=f"Title {external_id}",
        fetched_at=utcnow(),
    )


def test_resolve_topic_code_aliases():
    assert repos.resolve_topic_code("economy") == "economics"
    assert repos.resolve_topic_code("tech") == "science"
    assert repos.resolve_topic_code("security") == "forces"
    assert repos.resolve_topic_code("russia") == "russia"


@pytest.mark.asyncio
async def test_create_topic_idempotent(session_factory):
    async with session_factory() as session:
        first = await repos.create_topic(session, "custom-topic", "Кастом")
        await session.commit()
        second = await repos.create_topic(session, "custom-topic", "Кастом")
        await session.commit()
    assert first == second


@pytest.mark.asyncio
async def test_upsert_source_topic_reassigns_rubric(session_factory):
    async with session_factory() as session:
        await repos.create_topic(session, "custom-a", "A")
        await repos.create_topic(session, "custom-b", "B")
        await repos.upsert_source_topic(session, "lenta", "custom-a", "42")
        await session.commit()
        assert await repos.get_topic_rubrics(session, "custom-a", "lenta") == ["42"]

        # Same source rubric re-mapped to another topic: it moves, not duplicates.
        await repos.upsert_source_topic(session, "lenta", "custom-b", "42")
        await session.commit()
        assert await repos.get_topic_rubrics(session, "custom-a", "lenta") == []
        assert await repos.get_topic_rubrics(session, "custom-b", "lenta") == ["42"]


@pytest.mark.asyncio
async def test_remove_source_topic(session_factory):
    async with session_factory() as session:
        await repos.create_topic(session, "custom-remove", "Remove")
        await repos.upsert_source_topic(session, "lenta", "custom-remove", "77")
        await session.commit()
        await repos.remove_source_topic(session, "lenta", "77")
        await session.commit()
        assert await repos.get_topic_rubrics(session, "custom-remove", "lenta") == []


@pytest.mark.asyncio
async def test_list_topic_sources_and_source_topics(session_factory):
    async with session_factory() as session:
        mappings = await repos.list_topic_sources(session, "russia")
        assert {
            "source_code": "lenta",
            "rubric_code": "1",
            "is_active": 1,
        } in mappings

        source_topics = await repos.list_source_topics(session, "lenta")
        assert any(
            entry["topic_code"] == "russia" and entry["rubric_code"] == "1"
            for entry in source_topics
        )


@pytest.mark.asyncio
async def test_dev_split_collect_uses_mapping(session_factory):
    fake = FakeParser(items=[_news_item("russia", "ext-1")])
    split = DevSplit(session_factory, parsers={"lenta": lambda: fake})

    collected = await split.collect("russia")

    assert collected == 1
    assert fake.calls == [("russia", "1")]


@pytest.mark.asyncio
async def test_dev_split_collect_resolves_alias(session_factory):
    fake = FakeParser(items=[_news_item("economics", "ext-2")])
    split = DevSplit(session_factory, parsers={"lenta": lambda: fake})

    collected = await split.collect("economy")

    assert collected == 1
    assert fake.calls == [("economics", "4")]

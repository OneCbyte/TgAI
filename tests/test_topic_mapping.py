from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select

from bot import handlers_connect
from contracts.news import NewsItem
from db import models as m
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
        source_code="lenta",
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
async def test_set_channel_topics_rejects_all_with_concrete_topic(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=810201,
            tg_channel_id=-100810000201,
        )
        channel_id = channel.id
        with pytest.raises(repos.TopicSelectionError):
            await repos.set_channel_topics(
                session,
                channel_id,
                ["all", "russia"],
            )
        await session.rollback()
        assert await repos.get_channel_topic_codes(session, channel_id) == []


@pytest.mark.asyncio
async def test_set_channel_topics_allows_all_alone(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=810202,
            tg_channel_id=-100810000202,
        )
        await repos.set_channel_topics(session, channel.id, ["all"])
        await session.commit()
        assert await repos.get_channel_topic_codes(session, channel.id) == ["all"]


@pytest.mark.asyncio
async def test_set_channel_topics_allows_empty_selection(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=810204,
            tg_channel_id=-100810200204,
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        await session.commit()
        assert await repos.get_channel_topic_codes(session, channel.id) == [
            "russia"
        ]

        await repos.set_channel_topics(session, channel.id, [])
        await session.commit()

        assert await repos.get_channel_topic_codes(session, channel.id) == []
        count = await session.scalar(
            select(func.count(m.ChannelTopic.channel_id)).where(
                m.ChannelTopic.channel_id == channel.id
            )
        )
        assert count == 0


@pytest.mark.asyncio
async def test_set_channel_topics_normalizes_aliases(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=810203,
            tg_channel_id=-100810200203,
        )
        await repos.set_channel_topics(session, channel.id, ["economy", "tech"])
        await session.commit()
        assert await repos.get_channel_topic_codes(session, channel.id) == [
            "economics",
            "science",
        ]


@pytest.mark.asyncio
async def test_rbc_seed_mappings_and_deactivation(session_factory):
    async with session_factory() as session:
        mappings = await repos.list_source_topics(session, "rbc")
        assert {
            (entry["topic_code"], entry["rubric_code"], entry["is_active"])
            for entry in mappings
        } == {
            ("all", "all", 1),
            ("economics", "economics", 1),
            ("life", "society", 1),
            ("science", "tech", 1),
            ("sport", "sport", 1),
        }

        await repos.upsert_source_topic(session, "rbc", "world", "world")
        await session.commit()
        deactivated = await repos.deactivate_source_topics_except(
            session,
            "rbc",
            {"all", "economics", "tech", "sport", "society"},
        )
        await session.commit()

        assert deactivated == 1
        assert await repos.get_topic_rubrics(session, "world", "rbc") == []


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
async def test_get_active_topics_hides_aliases(session_factory):
    async with session_factory() as session:
        topics = await repos.get_active_topics(session)
        await session.commit()

    codes = {topic.code for topic in topics}
    assert "economy" not in codes
    assert "tech" not in codes
    assert "security" not in codes
    assert "economics" in codes
    assert "science" in codes
    assert "ussr" in codes


@pytest.mark.asyncio
async def test_start_settings_marks_existing_topics(
    session_factory, make_channel, monkeypatch
):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=970001, tg_channel_id=-100970000001
        )
        await repos.set_channel_topics(
            session,
            channel.id,
            ["russia", "economy"],
        )
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(handlers_connect, "session_factory", session_factory)
    state = AsyncMock()
    state.update_data = AsyncMock()
    state.set_state = AsyncMock()
    message = SimpleNamespace(answer=AsyncMock())

    await handlers_connect._start_settings(
        message, state, channel_id, "Test channel"
    )

    keyboard = message.answer.await_args.kwargs["reply_markup"]
    buttons = {
        button.callback_data: button.text
        for row in keyboard.inline_keyboard
        for button in row
    }
    assert buttons["topic:russia"].startswith("✅")
    assert buttons["topic:economics"].startswith("✅")
    assert "topic:economy" not in buttons
    assert state.update_data.await_args.kwargs["topics"] == [
        "russia",
        "economics",
    ]


@pytest.mark.asyncio
async def test_dev_split_collect_uses_source_rubrics(session_factory):
    async with session_factory() as session:
        lenta = await repos.get_source_by_code(session, "lenta")
        assert lenta is not None
        await repos.deactivate_source_topics_except(
            session,
            "lenta",
            {"1"},
        )
        await session.commit()
        source_id = lenta.id

    fake = FakeParser(items=[_news_item("russia", "ext-1")])
    split = DevSplit(session_factory, parsers={"lenta": lambda: fake})

    collected = await split.collect(source_id)

    assert collected == 1
    assert fake.calls == [("russia", "1")]


@pytest.mark.asyncio
async def test_dev_split_creates_grouped_news_and_source(session_factory):
    async with session_factory() as session:
        lenta = await repos.get_source_by_code(session, "lenta")
        assert lenta is not None
        await repos.deactivate_source_topics_except(
            session,
            "lenta",
            {"1"},
        )
        await session.commit()
        source_id = lenta.id

    fake = FakeParser(items=[_news_item("russia", "ext-3")])
    split = DevSplit(session_factory, parsers={"lenta": lambda: fake})

    assert await split.collect(source_id) == 1
    assert await split.cluster() == 1

    async with session_factory() as session:
        group = await session.scalar(select(m.GroupedNews))
        source = await session.scalar(select(m.GroupedNewsSource))
        news_count = await session.scalar(select(func.count(m.NewsItem.id)))

    assert group is not None
    assert group.title == "Title ext-3"
    assert source is not None
    assert source.grouped_news_id == group.id
    assert source.title == "Title ext-3"
    assert source.source_name == "Lenta.ru"
    assert news_count == 0

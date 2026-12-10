import json
import logging
from datetime import timedelta
from pathlib import Path

import pytest
import yaml
from sqlalchemy import func, select, update

from contracts.news import NewsItem
from db import models as m
from db import repos
from db.session import utcnow
from split.grouping import (
    MAX_GROUP_TITLE_CHARS,
    GroupingSplitter,
    GroupingValidationError,
    validate_group_response,
)


class FakeGroupingLLM:
    def __init__(self, response: str):
        self.response = response
        self.messages = []

    async def chat(self, messages, **kwargs):
        self.messages = messages
        return self.response


def _response(groups):
    return json.dumps({"groups": groups}, ensure_ascii=False)


def test_grouping_prompt_contains_clarifications():
    path = (
        Path(__file__).resolve().parent.parent
        / "prompts"
        / "grouping_v1.yaml"
    )
    data = yaml.safe_load(path.read_text(encoding="utf-8"))

    assert data["id"] == "grouping"
    assert data["version"] == 2
    assert "topic_code" not in data["system"]
    assert "source_name" in data["system"]
    assert "published_at" in data["system"]
    assert "существующих групп нет" in data["system"]
    assert "до 150 символов" in data["system"]


def test_grouping_build_messages_uses_yaml_prompt():
    split = GroupingSplitter(None, object(), parsers={})
    messages = split._build_messages([], [])

    assert "сервис кластеризации новостей" in messages[0]["content"]
    assert "source_name" in messages[0]["content"]
    assert "published_at" in messages[0]["content"]
    assert json.loads(messages[1]["content"]) == {
        "existing_groups": [],
        "items": [],
    }


def test_alexander_prompt_example_passes_validator():
    raw = _response(
        [
            {
                "existing_grouped_news_id": 486,
                "title": "ЦБ повысил ключевую ставку до 17%",
                "news_item_ids": [101, 102],
            },
            {
                "existing_grouped_news_id": None,
                "title": "Сборная России выиграла товарищеский матч со счётом 2:0",
                "news_item_ids": [103],
            },
        ]
    )

    groups = validate_group_response(
        raw,
        item_ids={101, 102, 103},
        existing_ids={486},
    )

    assert groups[0]["existing_grouped_news_id"] == 486
    assert groups[0]["news_item_ids"] == [101, 102]
    assert groups[1]["existing_grouped_news_id"] is None
    assert groups[1]["news_item_ids"] == [103]


def test_multiple_items_in_one_existing_group_are_valid():
    raw = _response(
        [
            {
                "existing_grouped_news_id": 486,
                "title": "ЦБ повысил ключевую ставку до 17%",
                "news_item_ids": [101, 102],
            },
        ]
    )

    groups = validate_group_response(
        raw,
        item_ids={101, 102},
        existing_ids={486},
    )

    assert groups == [
        {
            "title": "ЦБ повысил ключевую ставку до 17%",
            "news_item_ids": [101, 102],
            "existing_grouped_news_id": 486,
        }
    ]


def test_duplicate_existing_group_id_is_rejected():
    raw = _response(
        [
            {
                "existing_grouped_news_id": 486,
                "title": "A",
                "news_item_ids": [101],
            },
            {
                "existing_grouped_news_id": 486,
                "title": "B",
                "news_item_ids": [102],
            },
        ]
    )

    with pytest.raises(
        GroupingValidationError,
        match="appears in more than one group",
    ):
        validate_group_response(
            raw,
            item_ids={101, 102},
            existing_ids={486},
        )


def test_new_group_title_length_is_limited():
    title_150 = "Ж" * MAX_GROUP_TITLE_CHARS
    groups = validate_group_response(
        _response(
            [
                {
                    "existing_grouped_news_id": None,
                    "title": title_150,
                    "news_item_ids": [101],
                }
            ]
        ),
        item_ids={101},
        existing_ids=set(),
    )
    assert groups[0]["title"] == title_150

    title_151 = "Ж" * (MAX_GROUP_TITLE_CHARS + 1)
    with pytest.raises(
        GroupingValidationError,
        match="title is too long for a new group",
    ):
        validate_group_response(
            _response(
                [
                    {
                        "existing_grouped_news_id": None,
                        "title": title_151,
                        "news_item_ids": [101],
                    }
                ]
            ),
            item_ids={101},
            existing_ids=set(),
        )


def test_title_must_be_string_or_null():
    with pytest.raises(GroupingValidationError, match="title must be a string"):
        validate_group_response(
            _response(
                [
                    {
                        "existing_grouped_news_id": None,
                        "title": 123,
                        "news_item_ids": [101],
                    }
                ]
            ),
            item_ids={101},
            existing_ids=set(),
        )


def test_unknown_extra_fields_are_logged_but_ignored(caplog):
    raw = _response(
        [
            {
                "existing_grouped_news_id": None,
                "title": "A",
                "news_item_ids": [101],
                "confidence": 0.9,
            }
        ]
    )

    with caplog.at_level(logging.WARNING, logger="split.grouping"):
        groups = validate_group_response(
            raw,
            item_ids={101},
            existing_ids=set(),
        )

    assert groups == [
        {
            "title": "A",
            "news_item_ids": [101],
            "existing_grouped_news_id": None,
        }
    ]
    assert "extra group fields" in caplog.text


@pytest.mark.parametrize(
    "extra",
    [
        {"item_indexes": [0]},
        {"clusters": []},
        {"facts": ["extra"]},
        {"opinions": ["extra"]},
        {"summary": "extra"},
        {"url": "https://example.com"},
        {"source_name": "Lenta.ru"},
        {"body": "extra"},
    ],
)
def test_forbidden_group_fields_are_rejected(extra):
    group = {
        "existing_grouped_news_id": None,
        "title": "A",
        "news_item_ids": [101],
        **extra,
    }

    with pytest.raises(
        GroupingValidationError,
        match="forbidden group fields",
    ):
        validate_group_response(
            _response([group]),
            item_ids={101},
            existing_ids=set(),
        )


def test_empty_groups_are_rejected():
    with pytest.raises(
        GroupingValidationError,
        match="groups must be a non-empty list",
    ):
        validate_group_response(
            _response([]),
            item_ids={101},
            existing_ids=set(),
        )


def test_string_news_item_ids_are_rejected():
    with pytest.raises(
        GroupingValidationError,
        match="news_item_ids must contain integers",
    ):
        validate_group_response(
            _response(
                [
                    {
                        "existing_grouped_news_id": None,
                        "title": "A",
                        "news_item_ids": ["101"],
                    }
                ]
            ),
            item_ids={101},
            existing_ids=set(),
        )


async def _add_item(
    session,
    external_id: str,
    title: str = "Same event",
    image_urls: list[str] | None = None,
    topic_code: str = "russia",
) -> int:
    item = NewsItem(
        source_code="lenta",
        external_id=external_id,
        topic_code=topic_code,
        title=title,
        snippet="Short lead",
        body="Full body text",
        image_urls=image_urls,
        fetched_at=utcnow(),
    )
    assert await repos.upsert_news_item(session, item) is True
    return await session.scalar(
        select(m.NewsItem.id).where(m.NewsItem.external_id == external_id)
    )


@pytest.mark.asyncio
async def test_grouping_creates_group_and_copies_sources(session_factory):
    async with session_factory() as session:
        first_id = await _add_item(
            session,
            "group-1",
            image_urls=["https://example.test/group-1.jpg"],
        )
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

    assert await split.cluster() == 1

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
        seen_count = await session.scalar(
            select(m.NewsSeen.id).where(
                m.NewsSeen.external_id.in_(["group-1", "group-2"])
            ).limit(1)
        )

    assert group is not None
    assert group.title == "Same event"
    assert len(sources) == 2
    assert [source.source_name for source in sources] == ["Lenta.ru", "Lenta.ru"]
    assert sources[0].body == "Full body text"
    assert sources[0].snippet == "Short lead"
    assert sources[0].image_urls == ["https://example.test/group-1.jpg"]
    assert items == []
    assert seen_count is not None


@pytest.mark.asyncio
async def test_grouping_sends_lexically_similar_existing_group(
    session_factory,
    make_grouped_news,
):
    async with session_factory() as session:
        similar = await make_grouped_news(
            session,
            title="ЦБ повысил ключевую ставку до 17%",
        )
        for index in range(5):
            await make_grouped_news(
                session,
                title=f"Другое событие {index}",
            )
        await session.execute(
            update(m.GroupedNews)
            .where(m.GroupedNews.id == similar.id)
            .values(created_at=utcnow() - timedelta(hours=1))
        )
        item_id = await _add_item(
            session,
            "candidate-similar-1",
            title="Банк России поднял ключевую ставку до 17%",
        )
        await session.commit()

    response = _response(
        [
            {
                "existing_grouped_news_id": similar.id,
                "title": "ЦБ повысил ключевую ставку до 17%",
                "news_item_ids": [item_id],
            }
        ]
    )
    llm = FakeGroupingLLM(response)
    split = GroupingSplitter(
        session_factory,
        llm,
        parsers={},
        existing_limit=1,
    )

    assert await split.cluster() == 1

    payload = json.loads(llm.messages[1]["content"])
    assert payload["existing_groups"] == [
        {
            "grouped_news_id": similar.id,
            "title": "ЦБ повысил ключевую ставку до 17%",
        }
    ]


@pytest.mark.asyncio
async def test_grouping_clusters_items_from_different_topics(session_factory):
    async with session_factory() as session:
        first_id = await _add_item(
            session,
            "global-topic-1",
            topic_code="russia",
        )
        second_id = await _add_item(
            session,
            "global-topic-2",
            topic_code="economics",
        )
        await session.commit()

    response = json.dumps(
        {
            "groups": [
                {
                    "existing_grouped_news_id": None,
                    "title": "Global event",
                    "news_item_ids": [first_id, second_id],
                }
            ]
        }
    )
    split = GroupingSplitter(
        session_factory,
        FakeGroupingLLM(response),
        parsers={},
    )

    assert await split.cluster() == 1

    async with session_factory() as session:
        source_count = await session.scalar(
            select(func.count(m.GroupedNewsSource.id))
        )
        news_count = await session.scalar(
            select(func.count(m.NewsItem.id))
        )

    assert source_count == 2
    assert news_count == 0


@pytest.mark.asyncio
async def test_empty_new_group_title_falls_back_and_is_truncated(
    session_factory,
):
    long_title = "Ж" * 200
    async with session_factory() as session:
        item_id = await _add_item(
            session,
            "group-long-title",
            title=long_title,
        )
        await session.commit()

    split = GroupingSplitter(
        session_factory,
        FakeGroupingLLM(
            _response(
                [
                    {
                        "existing_grouped_news_id": None,
                        "title": "",
                        "news_item_ids": [item_id],
                    }
                ]
            )
        ),
        parsers={},
    )

    assert await split.cluster() == 1

    async with session_factory() as session:
        group = await session.scalar(select(m.GroupedNews))
    assert group is not None
    assert group.title == long_title[:MAX_GROUP_TITLE_CHARS]
    assert len(group.title) == MAX_GROUP_TITLE_CHARS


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
    assert await split.cluster() == 1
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
    assert await split.cluster() == 1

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
        await split.cluster()

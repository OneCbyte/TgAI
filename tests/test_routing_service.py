import json

import pytest
from sqlalchemy import select

from db import models as m
from db import repos
from routing.service import (
    ROUTING_MATCHER_VERSION,
    RoutingValidationError,
    parse_routing_response,
    route_channel_topics,
    strictness_allows,
)


class FakeLLM:
    def __init__(self, response: str | Exception) -> None:
        self.response = response
        self.calls = []

    async def chat(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


async def _setup_channel_topic_and_event(
    session_factory,
    make_channel,
    make_grouped_news,
    *,
    include_keywords: list[str],
    status: str = "active",
    title: str = "ЦБ повысил ключевую ставку до 17%",
    scope_mode: str = "all",
    custom_topic_topic_codes: list[str] | None = None,
    event_topic_codes: list[str] | None = None,
) -> tuple[int, int, int]:
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=960001,
            tg_channel_id=-100960000001,
        )
        owner_id = channel.created_by_client_id
        topic_id = await repos.create_custom_topic(
            session,
            channel_id=channel.id,
            created_by_client_id=owner_id,
            name="Экономика",
            description="Новости экономики и ставки",
            scope_mode=scope_mode,
            include_keywords=include_keywords,
            strictness="norm",
            status=status,
        )
        group = await make_grouped_news(
            session,
            title=title,
            topic_code="all",
        )
        lenta_id = await session.scalar(
            select(m.Source.id).where(m.Source.code == "lenta")
        )
        if custom_topic_topic_codes:
            broad_ids = list(
                await session.scalars(
                    select(m.Topic.id).where(
                        m.Topic.code.in_(custom_topic_topic_codes)
                    )
                )
            )
            await repos.set_custom_topic_topics(
                session,
                topic_id,
                broad_ids,
            )
        if event_topic_codes:
            event_broad_ids = list(
                await session.scalars(
                    select(m.Topic.id).where(
                        m.Topic.code.in_(event_topic_codes)
                    )
                )
            )
            await repos.insert_grouped_news_topics(
                session,
                group.id,
                event_broad_ids,
            )
        await repos.insert_grouped_news_source_data(
            session,
            grouped_news_id=group.id,
            news_item_id=None,
            source_id=lenta_id,
            source_name="Lenta.ru",
            title=title,
            body="Полный текст события",
            snippet="Ключевая ставка повышена",
            url="https://example.test/event",
            published_at=None,
            position=0,
        )
        await session.commit()
        return channel.id, topic_id, group.id


def _match_response(grouped_news_id, custom_topic_id):
    return json.dumps(
        {
            "matches": [
                {
                    "grouped_news_id": grouped_news_id,
                    "custom_topic_id": custom_topic_id,
                    "relevance": "exact",
                    "confidence": "high",
                    "reason": "Событие прямо про ставку",
                }
            ]
        },
        ensure_ascii=False,
    )


@pytest.mark.asyncio
async def test_route_channel_writes_llm_match(
    session_factory,
    make_channel,
    make_grouped_news,
):
    channel_id, topic_id, group_id = await _setup_channel_topic_and_event(
        session_factory,
        make_channel,
        make_grouped_news,
        include_keywords=["ключевая ставка"],
    )
    llm = FakeLLM(_match_response(group_id, topic_id))

    written = await route_channel_topics(
        session_factory,
        llm,
        channel_id,
    )

    async with session_factory() as session:
        decision = await session.scalar(
            select(m.GroupedNewsCustomTopic).where(
                m.GroupedNewsCustomTopic.grouped_news_id == group_id,
                m.GroupedNewsCustomTopic.custom_topic_id == topic_id,
            )
        )

    assert written == 1
    assert len(llm.calls) == 1
    assert decision is not None
    assert decision.relevance == "exact"
    assert decision.confidence == "high"
    assert decision.reason == "Событие прямо про ставку"
    assert decision.matcher == "llm"
    assert decision.topic_version == 1
    assert decision.matcher_version == ROUTING_MATCHER_VERSION


@pytest.mark.asyncio
async def test_broad_scope_requires_event_broad_label(
    session_factory,
    make_channel,
    make_grouped_news,
):
    channel_id, topic_id, group_id = await _setup_channel_topic_and_event(
        session_factory,
        make_channel,
        make_grouped_news,
        include_keywords=["ключевая ставка"],
        scope_mode="broad",
        custom_topic_topic_codes=["russia"],
        event_topic_codes=["economics"],
    )
    llm = FakeLLM(_match_response(group_id, topic_id))

    written = await route_channel_topics(
        session_factory,
        llm,
        channel_id,
    )

    assert written == 0
    assert llm.calls == []


@pytest.mark.asyncio
async def test_broad_scope_allows_intersecting_event_label(
    session_factory,
    make_channel,
    make_grouped_news,
):
    channel_id, topic_id, group_id = await _setup_channel_topic_and_event(
        session_factory,
        make_channel,
        make_grouped_news,
        include_keywords=["ключевая ставка"],
        scope_mode="broad",
        custom_topic_topic_codes=["russia"],
        event_topic_codes=["russia"],
    )
    llm = FakeLLM(_match_response(group_id, topic_id))

    written = await route_channel_topics(
        session_factory,
        llm,
        channel_id,
    )

    assert written == 1
    assert len(llm.calls) == 1


@pytest.mark.asyncio
async def test_already_solved_pair_is_not_sent_to_llm(
    session_factory,
    make_channel,
    make_grouped_news,
):
    channel_id, topic_id, group_id = await _setup_channel_topic_and_event(
        session_factory,
        make_channel,
        make_grouped_news,
        include_keywords=["ключевая ставка"],
    )
    async with session_factory() as session:
        await repos.upsert_grouped_news_custom_topics(
            session,
            [
                {
                    "grouped_news_id": group_id,
                    "custom_topic_id": topic_id,
                    "relevance": "exact",
                    "confidence": "high",
                    "reason": "already",
                    "matcher": "llm",
                    "topic_version": 1,
                    "matcher_version": ROUTING_MATCHER_VERSION,
                    "decided_at": None,
                }
            ],
        )
        await session.commit()

    llm = FakeLLM(_match_response(group_id, topic_id))
    written = await route_channel_topics(
        session_factory,
        llm,
        channel_id,
    )

    assert written == 0
    assert llm.calls == []

    async with session_factory() as session:
        decision = await session.scalar(
            select(m.GroupedNewsCustomTopic).where(
                m.GroupedNewsCustomTopic.grouped_news_id == group_id,
                m.GroupedNewsCustomTopic.custom_topic_id == topic_id,
            )
        )
    assert decision is not None
    assert decision.reason == "already"


@pytest.mark.asyncio
async def test_zero_lexical_score_does_not_call_llm(
    session_factory,
    make_channel,
    make_grouped_news,
):
    channel_id, topic_id, _ = await _setup_channel_topic_and_event(
        session_factory,
        make_channel,
        make_grouped_news,
        include_keywords=["космический аппарат"],
    )
    llm = FakeLLM(_match_response(1, topic_id))

    written = await route_channel_topics(
        session_factory,
        llm,
        channel_id,
    )

    assert written == 0
    assert llm.calls == []


@pytest.mark.asyncio
async def test_paused_topic_is_not_routed(
    session_factory,
    make_channel,
    make_grouped_news,
):
    channel_id, topic_id, group_id = await _setup_channel_topic_and_event(
        session_factory,
        make_channel,
        make_grouped_news,
        include_keywords=["ключевая ставка"],
        status="paused",
    )
    llm = FakeLLM(_match_response(group_id, topic_id))

    written = await route_channel_topics(
        session_factory,
        llm,
        channel_id,
    )

    assert written == 0
    assert llm.calls == []


@pytest.mark.asyncio
async def test_invalid_json_does_not_write(
    session_factory,
    make_channel,
    make_grouped_news,
):
    channel_id, topic_id, group_id = await _setup_channel_topic_and_event(
        session_factory,
        make_channel,
        make_grouped_news,
        include_keywords=["ключевая ставка"],
    )
    llm = FakeLLM("not json")

    with pytest.raises(RoutingValidationError):
        await route_channel_topics(
            session_factory,
            llm,
            channel_id,
        )

    async with session_factory() as session:
        count = await session.scalar(
            select(m.GroupedNewsCustomTopic.id).where(
                m.GroupedNewsCustomTopic.grouped_news_id == group_id,
                m.GroupedNewsCustomTopic.custom_topic_id == topic_id,
            )
        )

    assert count is None


@pytest.mark.asyncio
async def test_stale_topic_version_is_replaced_by_empty_llm_result(
    session_factory,
    make_channel,
    make_grouped_news,
):
    channel_id, topic_id, group_id = await _setup_channel_topic_and_event(
        session_factory,
        make_channel,
        make_grouped_news,
        include_keywords=["ключевая ставка"],
    )
    async with session_factory() as session:
        await repos.upsert_grouped_news_custom_topics(
            session,
            [
                {
                    "grouped_news_id": group_id,
                    "custom_topic_id": topic_id,
                    "relevance": "exact",
                    "confidence": "high",
                    "reason": "old",
                    "matcher": "llm",
                    "topic_version": 1,
                    "matcher_version": ROUTING_MATCHER_VERSION,
                    "decided_at": None,
                }
            ],
        )
        topic = await repos.get_custom_topic(session, topic_id)
        assert topic is not None
        await repos.update_custom_topic(
            session,
            topic_id,
            description="Новое описание темы экономики",
        )
        await session.commit()

    llm = FakeLLM(json.dumps({"matches": []}))
    written = await route_channel_topics(
        session_factory,
        llm,
        channel_id,
    )

    async with session_factory() as session:
        count = await session.scalar(
            select(m.GroupedNewsCustomTopic.id).where(
                m.GroupedNewsCustomTopic.grouped_news_id == group_id,
                m.GroupedNewsCustomTopic.custom_topic_id == topic_id,
            )
        )

    assert written == 0
    assert len(llm.calls) == 1
    assert count is None


def test_parse_rejects_unknown_and_duplicate_pairs():
    allowed = {(10, 1)}
    unknown = json.dumps(
        {
            "matches": [
                {
                    "grouped_news_id": 11,
                    "custom_topic_id": 1,
                    "relevance": "exact",
                    "confidence": "high",
                    "reason": "x",
                }
            ]
        }
    )
    duplicate = json.dumps(
        {
            "matches": [
                {
                    "grouped_news_id": 10,
                    "custom_topic_id": 1,
                    "relevance": "exact",
                    "confidence": "high",
                    "reason": "x",
                },
                {
                    "grouped_news_id": 10,
                    "custom_topic_id": 1,
                    "relevance": "related",
                    "confidence": "low",
                    "reason": "y",
                },
            ]
        }
    )

    with pytest.raises(RoutingValidationError):
        parse_routing_response(unknown, allowed)
    with pytest.raises(RoutingValidationError):
        parse_routing_response(duplicate, allowed)


def test_strictness_is_nested():
    assert strictness_allows("narrower", "exact", "high")
    assert not strictness_allows("narrower", "exact", "medium")
    assert not strictness_allows("narrower", "related", "high")

    assert strictness_allows("norm", "exact", "medium")
    assert strictness_allows("norm", "related", "high")
    assert not strictness_allows("norm", "related", "medium")

    assert strictness_allows("wider", "exact", "low")
    assert strictness_allows("wider", "related", "low")

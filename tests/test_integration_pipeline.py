import json
import uuid
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select, update

from bot import handlers_drafts
from contracts.news import NewsItem
from db import models as m
from db import repos
from db.session import utcnow
from routing.service import route_channel_topics
from split.grouping import GroupingSplitter
from worker.generation import generate_for_channel
from worker.publishing import publish_draft


class FakeLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.index = 0

    async def chat(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        if self.index >= len(self.responses):
            raise AssertionError("unexpected LLM call")
        response = self.responses[self.index]
        self.index += 1
        if isinstance(response, Exception):
            raise response
        return response


class FakeStylizeLLM:
    model = "test-model"

    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.messages = []

    async def chat(self, messages, **kwargs):
        self.messages = messages
        return self.reply


def _group_response(item_ids: list[int], title: str) -> str:
    return json.dumps(
        {
            "groups": [
                {
                    "existing_grouped_news_id": None,
                    "title": title,
                    "news_item_ids": item_ids,
                }
            ]
        },
        ensure_ascii=False,
    )


def _routing_response(grouped_news_id: int, custom_topic_id: int) -> str:
    return json.dumps(
        {
            "matches": [
                {
                    "grouped_news_id": grouped_news_id,
                    "custom_topic_id": custom_topic_id,
                    "relevance": "exact",
                    "confidence": "high",
                    "reason": "Событие про ставку",
                }
            ]
        },
        ensure_ascii=False,
    )


async def _source_id(session, code: str) -> int:
    source_id = await session.scalar(
        select(m.Source.id).where(m.Source.code == code)
    )
    assert source_id is not None
    return source_id


async def _add_news(
    session,
    external_id: str,
    *,
    title: str,
    topic_code: str = "russia",
    source_code: str = "lenta",
) -> int:
    item = NewsItem(
        source_code=source_code,
        external_id=external_id,
        topic_code=topic_code,
        title=title,
        snippet=f"{title}. Кратко.",
        body=f"{title}. Полный текст.",
        fetched_at=utcnow(),
    )
    assert await repos.upsert_news_item(session, item) is True
    source_id = await _source_id(session, source_code)
    news_id = await session.scalar(
        select(m.NewsItem.id).where(
            m.NewsItem.source_id == source_id,
            m.NewsItem.external_id == external_id,
        )
    )
    assert news_id is not None
    return news_id


async def _attach_group_source(
    session,
    group_id: int,
    source_id: int,
    *,
    source_name: str,
    title: str,
    body: str,
    url: str,
    position: int,
) -> None:
    await repos.insert_grouped_news_source_data(
        session,
        grouped_news_id=group_id,
        news_item_id=None,
        source_id=source_id,
        source_name=source_name,
        title=title,
        body=body,
        url=url,
        published_at=None,
        position=position,
    )


def _generation_ctx(session_factory, mock_bot, llm, redis=None):
    return {
        "session_factory": session_factory,
        "bot": mock_bot,
        "llm": llm,
        "redis": redis or AsyncMock(),
    }


def _callback(data: str, user_id: int):
    return SimpleNamespace(
        data=data,
        from_user=SimpleNamespace(id=user_id, username=None, first_name="A"),
        message=SimpleNamespace(
            chat=SimpleNamespace(id=user_id),
            answer=AsyncMock(),
        ),
        answer=AsyncMock(),
    )


@pytest.mark.asyncio
async def test_full_pipeline_source_news_group_routing_draft_publication(
    session_factory,
    make_channel,
    mock_bot,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=980001,
            tg_channel_id=-100980000001,
            mode="auto",
        )
        await repos.set_channel_topics(session, channel.id, ["world"])
        topic_id = await repos.create_custom_topic(
            session,
            channel_id=channel.id,
            created_by_client_id=channel.created_by_client_id,
            name="Ставка",
            description="События о ключевой ставке",
            scope_mode="all",
            include_keywords=["ключевая ставка"],
            strictness="norm",
            status="active",
        )
        item_id = await _add_news(
            session,
            "pipeline-1",
            title="ЦБ повысил ключевую ставку до 17%",
        )
        await repos.upsert_job(session, channel.id, status="scheduled")
        await session.commit()
        channel_id = channel.id

    split = GroupingSplitter(
        session_factory,
        FakeLLM([_group_response([item_id], "ЦБ повысил ключевую ставку до 17%")]),
        parsers={},
    )
    assert await split.cluster() == 1

    async with session_factory() as session:
        group = await session.scalar(select(m.GroupedNews))
        assert group is not None
        group_id = group.id
        history = await session.scalar(
            select(m.EventHistory).where(
                m.EventHistory.grouped_news_id == group_id
            )
        )
    assert history is not None

    routing_llm = FakeLLM([_routing_response(group_id, topic_id)])
    assert (
        await route_channel_topics(
            session_factory,
            routing_llm,
            channel_id,
        )
        == 1
    )

    async with session_factory() as session:
        info = await repos.get_channel_generation_info(session, channel_id)
    assert info is not None

    generation_llm = AsyncMock()
    generation_llm.chat = AsyncMock(return_value="Готовый пост без ссылок")
    redis = AsyncMock()
    redis.enqueue_job = AsyncMock(return_value=None)
    await generate_for_channel(
        _generation_ctx(session_factory, mock_bot, generation_llm, redis),
        info,
    )
    redis.enqueue_job.assert_awaited_once()
    draft_id = redis.enqueue_job.await_args.args[1]

    await publish_draft(
        {"session_factory": session_factory, "bot": mock_bot},
        draft_id,
    )

    async with session_factory() as session:
        draft = await repos.get_draft(session, draft_id)
        publication = await repos.get_publication_by_draft(session, draft_id)
        channel = await session.get(m.Channel, channel_id)
        consumption = await session.scalar(
            select(m.ConsumptionJournal).where(
                m.ConsumptionJournal.channel_id == channel_id
            )
        )

    assert draft is not None
    assert draft.status == "published"
    assert publication is not None
    assert publication.status == "sent"
    assert channel is not None
    assert channel.posts_count == 1
    assert consumption is not None
    assert consumption.kind == "auto"


@pytest.mark.asyncio
async def test_two_channels_share_one_telegram_source(
    session_factory,
    make_channel,
    make_grouped_news,
    mock_bot,
):
    async with session_factory() as session:
        first = await make_channel(
            session,
            tg_user_id=980011,
            tg_channel_id=-100980000011,
        )
        second = await make_channel(
            session,
            tg_user_id=980012,
            tg_channel_id=-100980000012,
        )
        await repos.set_channel_topics(session, first.id, ["russia"])
        await repos.set_channel_topics(session, second.id, ["russia"])
        source_code = f"tg_shared_{uuid.uuid4().hex[:10]}"
        source = m.Source(
            code=source_code,
            kind="telegram",
            is_enabled=1,
            poll_interval_sec=120,
        )
        session.add(source)
        await session.flush()
        source_id = source.id
        await repos.subscribe_channel_to_source(session, first.id, source_id)
        await repos.subscribe_channel_to_source(session, second.id, source_id)
        group = await make_grouped_news(
            session,
            title="Shared Telegram event",
        )
        await _attach_group_source(
            session,
            group.id,
            source_id,
            source_name="Shared TG",
            title="Shared Telegram event",
            body="Один общий Telegram-источник.",
            url="https://t.me/shared/1",
            position=0,
        )
        await session.commit()
        first_id = first.id
        second_id = second.id
        group_id = group.id

    async with session_factory() as session:
        source_count = await session.scalar(
            select(func.count(m.Source.id)).where(
                m.Source.code == source_code
            )
        )
        subscriptions = await session.scalar(
            select(func.count(m.ChannelSource.id)).where(
                m.ChannelSource.source_id == source_id
            )
        )
        first_pick = await repos.pick_fresh_grouped_news(session, first_id)
        second_pick = await repos.pick_fresh_grouped_news(session, second_id)

    assert source_count == 1
    assert subscriptions == 2
    assert first_pick is not None and first_pick.id == group_id
    assert second_pick is not None and second_pick.id == group_id

    for channel_id in (first_id, second_id):
        llm = AsyncMock()
        llm.chat = AsyncMock(return_value="Пост из общего источника")
        async with session_factory() as session:
            info = await repos.get_channel_generation_info(session, channel_id)
        assert info is not None
        await generate_for_channel(
            _generation_ctx(session_factory, mock_bot, llm),
            info,
        )

    async with session_factory() as session:
        draft_count = await session.scalar(
            select(func.count(m.Draft.id)).where(
                m.Draft.channel_id.in_([first_id, second_id])
            )
        )
    assert draft_count == 2


@pytest.mark.asyncio
async def test_group_projects_only_allowed_source_and_title(
    session_factory,
    make_channel,
    make_grouped_news,
    mock_bot,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=980021,
            tg_channel_id=-100980000021,
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        await repos.save_settings(
            session,
            channel.id,
            show_source_links=1,
        )
        group = await make_grouped_news(
            session,
            title="Синтетический заголовок группы",
        )
        await _attach_group_source(
            session,
            group.id,
            await _source_id(session, "lenta"),
            source_name="Lenta.ru",
            title="Разрешённый заголовок",
            body="Разрешённый текст",
            url="https://example.test/allowed",
            position=0,
        )
        foreign = m.Source(
            code=f"tg_foreign_{uuid.uuid4().hex[:10]}",
            kind="telegram",
            is_enabled=1,
            poll_interval_sec=120,
        )
        session.add(foreign)
        await session.flush()
        await _attach_group_source(
            session,
            group.id,
            foreign.id,
            source_name="Foreign TG",
            title="Чужой заголовок",
            body="Чужой текст",
            url="https://t.me/foreign/1",
            position=1,
        )
        await session.commit()
        channel_id = channel.id

    llm = AsyncMock()
    llm.chat = AsyncMock(return_value="Пост только по разрешённому источнику")
    async with session_factory() as session:
        info = await repos.get_channel_generation_info(session, channel_id)
    assert info is not None
    await generate_for_channel(
        _generation_ctx(session_factory, mock_bot, llm),
        info,
    )

    user_content = llm.chat.await_args.args[0][1]["content"]
    assert "Разрешённый заголовок" in user_content
    assert "Разрешённый текст" in user_content
    assert "Чужой заголовок" not in user_content
    assert "Чужой текст" not in user_content
    assert "Синтетический заголовок группы" not in user_content

    async with session_factory() as session:
        draft = await session.scalar(
            select(m.Draft).where(m.Draft.channel_id == channel_id)
        )
    assert draft is not None
    assert draft.source_links == [
        {
            "source_name": "Lenta.ru",
            "url": "https://example.test/allowed",
        }
    ]


@pytest.mark.asyncio
async def test_custom_topic_only_event_is_delivered(
    session_factory,
    make_channel,
    make_grouped_news,
    mock_bot,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=980031,
            tg_channel_id=-100980000031,
        )
        await repos.set_channel_topics(session, channel.id, ["world"])
        topic_id = await repos.create_custom_topic(
            session,
            channel_id=channel.id,
            created_by_client_id=channel.created_by_client_id,
            name="Ставка",
            description="События о ставке",
            scope_mode="all",
            include_keywords=["ставка"],
            status="active",
        )
        group = await make_grouped_news(
            session,
            title="ЦБ повысил ключевую ставку",
        )
        await _attach_group_source(
            session,
            group.id,
            await _source_id(session, "lenta"),
            source_name="Lenta.ru",
            title="ЦБ повысил ключевую ставку",
            body="Тело события",
            url="https://example.test/custom",
            position=0,
        )
        await repos.upsert_grouped_news_custom_topics(
            session,
            [
                {
                    "grouped_news_id": group.id,
                    "custom_topic_id": topic_id,
                    "relevance": "exact",
                    "confidence": "high",
                    "reason": "Совпадение",
                    "matcher": "llm",
                    "topic_version": 1,
                    "matcher_version": "llm_v1",
                    "decided_at": utcnow(),
                }
            ],
        )
        await session.commit()
        channel_id = channel.id
        group_id = group.id

    async with session_factory() as session:
        assert (
            await repos.pick_fresh_grouped_news(session, channel_id)
        ).id == group_id

    llm = AsyncMock()
    llm.chat = AsyncMock(return_value="Пост по кастомной теме")
    async with session_factory() as session:
        info = await repos.get_channel_generation_info(session, channel_id)
    assert info is not None
    await generate_for_channel(
        _generation_ctx(session_factory, mock_bot, llm),
        info,
    )
    async with session_factory() as session:
        draft = await session.scalar(
            select(m.Draft).where(m.Draft.channel_id == channel_id)
        )
    assert draft is not None


@pytest.mark.asyncio
async def test_event_without_matching_topic_is_not_generated(
    session_factory,
    make_channel,
    make_grouped_news,
    mock_bot,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=980041,
            tg_channel_id=-100980000041,
        )
        await repos.set_channel_topics(session, channel.id, ["world"])
        group = await make_grouped_news(
            session,
            topic_code="russia",
            title="Не подходит каналу",
        )
        await _attach_group_source(
            session,
            group.id,
            await _source_id(session, "lenta"),
            source_name="Lenta.ru",
            title="Не подходит каналу",
            body="Тело события",
            url="https://example.test/unmatched",
            position=0,
        )
        await session.commit()
        channel_id = channel.id

    async with session_factory() as session:
        assert await repos.pick_fresh_grouped_news(session, channel_id) is None
        info = await repos.get_channel_generation_info(session, channel_id)
    assert info is not None

    llm = AsyncMock()
    await generate_for_channel(
        _generation_ctx(session_factory, mock_bot, llm),
        info,
    )

    llm.chat.assert_not_awaited()
    async with session_factory() as session:
        draft_count = await session.scalar(
            select(func.count(m.Draft.id)).where(
                m.Draft.channel_id == channel_id
            )
        )
    assert draft_count == 0


@pytest.mark.asyncio
async def test_consumption_journal_prevents_second_draft(
    session_factory,
    make_channel,
    make_grouped_news,
    mock_bot,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=980051,
            tg_channel_id=-100980000051,
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        group = await make_grouped_news(session, title="Одно событие")
        await _attach_group_source(
            session,
            group.id,
            await _source_id(session, "lenta"),
            source_name="Lenta.ru",
            title="Одно событие",
            body="Тело события",
            url="https://example.test/one",
            position=0,
        )
        await session.commit()
        channel_id = channel.id
        group_id = group.id

    llm = AsyncMock()
    llm.chat = AsyncMock(return_value="Пост")
    async with session_factory() as session:
        info = await repos.get_channel_generation_info(session, channel_id)
    assert info is not None
    await generate_for_channel(
        _generation_ctx(session_factory, mock_bot, llm),
        info,
    )
    await generate_for_channel(
        _generation_ctx(session_factory, mock_bot, llm),
        info,
    )

    async with session_factory() as session:
        draft_count = await session.scalar(
            select(func.count(m.Draft.id)).where(
                m.Draft.channel_id == channel_id
            )
        )
        journal = await session.scalar(
            select(m.ConsumptionJournal).where(
                m.ConsumptionJournal.channel_id == channel_id,
                m.ConsumptionJournal.grouped_news_id == group_id,
            )
        )
    assert draft_count == 1
    assert journal is not None


@pytest.mark.asyncio
async def test_broad_scope_does_not_match_event_without_broad_label(
    session_factory,
    make_channel,
    make_grouped_news,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=980061,
            tg_channel_id=-100980000061,
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        owner_id = channel.created_by_client_id
        topic_id = await repos.create_custom_topic(
            session,
            channel_id=channel.id,
            created_by_client_id=owner_id,
            name="Ставка",
            description="События о ставке",
            scope_mode="broad",
            include_keywords=["ключевая ставка"],
            strictness="norm",
            status="active",
        )
        await repos.set_custom_topic_topics(
            session,
            topic_id,
            [
                await session.scalar(
                    select(m.Topic.id).where(m.Topic.code == "russia")
                )
            ],
        )
        group = await make_grouped_news(
            session,
            topic_code="economics",
            title="ЦБ повысил ключевую ставку",
        )
        await _attach_group_source(
            session,
            group.id,
            await _source_id(session, "lenta"),
            source_name="Lenta.ru",
            title="ЦБ повысил ключевую ставку",
            body="Тело события",
            url="https://example.test/broad",
            position=0,
        )
        await session.commit()
        channel_id = channel.id
        group_id = group.id

    llm = FakeLLM([_routing_response(group_id, topic_id)])
    written = await route_channel_topics(session_factory, llm, channel_id)

    async with session_factory() as session:
        decision_count = await session.scalar(
            select(func.count(m.GroupedNewsCustomTopic.id)).where(
                m.GroupedNewsCustomTopic.grouped_news_id == group_id
            )
        )
    assert written == 0
    assert llm.calls == []
    assert decision_count == 0


@pytest.mark.asyncio
async def test_manual_stylize_no_group_original_text_and_repeat(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 980071
    original_text = "Исходный текст без искажений"
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100980000071,
        )
        draft_id = await repos.create_draft(
            session,
            channel.id,
            None,
            original_text,
            source="manual",
        )
        await session.commit()

    first_llm = FakeStylizeLLM("Первый стиль")
    second_llm = FakeStylizeLLM("Второй стиль")
    clients = iter([first_llm, second_llm])
    monkeypatch.setattr(handlers_drafts, "session_factory", session_factory)
    monkeypatch.setattr(
        handlers_drafts,
        "_make_llm_client",
        lambda: next(clients),
    )
    monkeypatch.setattr(
        handlers_drafts,
        "refresh_draft_previews",
        AsyncMock(return_value=None),
    )

    callback = _callback(f"draft:stylize:{draft_id}", tg_user_id)
    await handlers_drafts.stylize_draft(callback, AsyncMock())
    await handlers_drafts.stylize_draft(callback, AsyncMock())

    second_user_content = second_llm.messages[1]["content"]
    async with session_factory() as session:
        draft = await repos.get_draft(session, draft_id)
        group_count = await session.scalar(
            select(func.count(m.GroupedNews.id))
        )
        source_count = await session.scalar(
            select(func.count(m.GroupedNewsSource.id))
        )
    assert draft is not None
    assert draft.text == "Второй стиль"
    assert draft.version == 3
    assert draft.grouped_news_id is None
    assert draft.generation_meta["original_text"] == original_text
    assert group_count == 0
    assert source_count == 0
    assert original_text in second_user_content
    assert "Первый стиль" not in second_user_content


@pytest.mark.asyncio
async def test_lexical_candidate_selection_prefers_similar_not_fresh(
    session_factory,
    make_grouped_news,
):
    async with session_factory() as session:
        similar = await make_grouped_news(
            session,
            title="ЦБ повысил ключевую ставку до 17%",
        )
        decoys = []
        for index in range(5):
            decoys.append(
                await make_grouped_news(
                    session,
                    title=f"Свежая посторонняя новость {index}",
                )
            )
        await session.execute(
            update(m.GroupedNews)
            .where(m.GroupedNews.id == similar.id)
            .values(created_at=utcnow() - timedelta(hours=1))
        )
        item_id = await _add_news(
            session,
            "lexical-1",
            title="Банк России поднял ключевую ставку до 17%",
        )
        await session.commit()
        similar_id = similar.id
        decoy_ids = {group.id for group in decoys}

    llm = FakeLLM(
        [
            json.dumps(
                {
                    "groups": [
                        {
                            "existing_grouped_news_id": similar_id,
                            "title": "ЦБ повысил ключевую ставку до 17%",
                            "news_item_ids": [item_id],
                        }
                    ]
                },
                ensure_ascii=False,
            )
        ]
    )
    split = GroupingSplitter(
        session_factory,
        llm,
        parsers={},
        existing_limit=1,
    )
    assert await split.cluster() == 1

    payload = json.loads(llm.calls[0][0][1]["content"])
    assert payload["existing_groups"][0]["grouped_news_id"] == similar_id
    assert all(
        group["grouped_news_id"] not in decoy_ids
        for group in payload["existing_groups"]
    )


@pytest.mark.asyncio
async def test_event_history_survives_group_deletion(
    session_factory,
):
    async with session_factory() as session:
        item_id = await _add_news(
            session,
            "history-1",
            title="Событие для истории",
        )
        await session.commit()

    split = GroupingSplitter(
        session_factory,
        FakeLLM([_group_response([item_id], "Событие для истории")]),
        parsers={},
    )
    assert await split.cluster() == 1

    async with session_factory() as session:
        group = await session.scalar(select(m.GroupedNews))
        assert group is not None
        group_id = group.id
        history = await session.scalar(
            select(m.EventHistory).where(
                m.EventHistory.grouped_news_id == group_id
            )
        )
        assert history is not None
        anchor_key = history.anchor_key
        await repos.delete_grouped_news_by_ids(session, [group_id])
        await session.commit()

    async with session_factory() as session:
        history = await session.scalar(
            select(m.EventHistory).where(
                m.EventHistory.grouped_news_id == group_id
            )
        )
    assert history is not None
    assert history.anchor_key == anchor_key

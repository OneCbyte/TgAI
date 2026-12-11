import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select

from bot import handlers_topics
from bot import keyboards_topics as kb
from bot.menu import (
    MENU_MY_TOPICS,
    main_menu_keyboard,
)
from bot.states import CustomTopicStates
from db import models as m
from db import repos
from db.session import utcnow
from routing.service import verify_candidates


DESCRIPTION = (
    "Подробно о ключевой ставке, инфляции, решениях Центрального банка "
    "и их влиянии на экономику России."
)


class FakeState:
    def __init__(self, data=None):
        self.data = data or {}
        self.state = None

    async def get_data(self):
        return dict(self.data)

    async def update_data(self, **kwargs):
        self.data.update(kwargs)

    async def set_state(self, state):
        self.state = state

    async def clear(self):
        self.data = {}
        self.state = None


class FakeKeywordLLM:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.kwargs = {}
        self.messages = []

    async def chat(self, messages, **kwargs):
        self.messages = messages
        self.kwargs = kwargs
        return self.reply


class EchoRoutingLLM:
    def __init__(
        self,
        *,
        relevance: str = "exact",
        confidence: str = "high",
    ) -> None:
        self.relevance = relevance
        self.confidence = confidence
        self.kwargs = {}
        self.payload = None

    async def chat(self, messages, **kwargs):
        self.kwargs = kwargs
        self.payload = json.loads(messages[-1]["content"])
        matches = [
            {
                "grouped_news_id": pair["grouped_news_id"],
                "custom_topic_id": pair["custom_topic_id"],
                "relevance": self.relevance,
                "confidence": self.confidence,
                "reason": "Событие прямо про тему",
            }
            for pair in self.payload["candidate_pairs"]
        ]
        return json.dumps({"matches": matches}, ensure_ascii=False)


def _user(tg_user_id: int):
    return SimpleNamespace(
        id=tg_user_id,
        username="tester",
        first_name="Tester",
    )


def _message(text: str, tg_user_id: int):
    return SimpleNamespace(
        text=text,
        from_user=_user(tg_user_id),
        chat=SimpleNamespace(id=tg_user_id),
        answer=AsyncMock(),
    )


def _callback(data: str, tg_user_id: int):
    return SimpleNamespace(
        data=data,
        from_user=_user(tg_user_id),
        message=SimpleNamespace(
            chat=SimpleNamespace(id=tg_user_id),
            answer=AsyncMock(),
            edit_text=AsyncMock(),
            edit_reply_markup=AsyncMock(),
        ),
        answer=AsyncMock(),
    )


def _texts(callback) -> list[str]:
    texts = [
        call.args[0]
        for call in callback.message.edit_text.await_args_list
        if call.args
    ]
    texts.extend(
        call.args[0]
        for call in callback.message.answer.await_args_list
        if call.args
    )
    return texts


def _callbacks(keyboard) -> set[str]:
    return {
        button.callback_data
        for row in keyboard.inline_keyboard
        for button in row
        if button.callback_data
    }


def _keyword_reply(
    include: list[str] | None = None,
    synonyms: list[str] | None = None,
    exclude: list[str] | None = None,
) -> str:
    return json.dumps(
        {
            "include_keywords": include or ["ключевая ставка"],
            "synonyms": synonyms or ["ЦБ"],
            "exclude_keywords": exclude or [],
        },
        ensure_ascii=False,
    )


async def _add_event_history(
    session,
    grouped_news_id: int,
    title: str,
    snippet: str,
) -> None:
    await repos.insert_event_history(
        session,
        grouped_news_id=grouped_news_id,
        anchor_key=f"anchor-{grouped_news_id}",
        title=title,
        snippet=snippet,
        created_at=utcnow(),
    )


async def _setup_event(
    session_factory,
    make_channel,
    make_grouped_news,
    *,
    tg_user_id: int,
    tg_channel_id: int,
    title: str = "ЦБ повысил ключевую ставку",
    snippet: str = "Ключевая ставка выросла",
) -> tuple[int, int, int]:
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=tg_channel_id,
        )
        group = await make_grouped_news(
            session,
            topic_code="russia",
            title=title,
        )
        await _add_event_history(session, group.id, title, snippet)
        await session.commit()
        return channel.id, group.id, channel.created_by_client_id


async def _open_own_wizard(
    session_factory,
    state,
    tg_user_id: int,
) -> None:
    callback = _callback(kb.TOPIC_CREATE, tg_user_id)
    await handlers_topics.create_topic(callback, state)
    own_callback = _callback(kb.TOPIC_CREATE_OWN, tg_user_id)
    await handlers_topics.create_topic_own(own_callback, state)
    assert state.state == CustomTopicStates.waiting_name


async def _start_wizard(
    session_factory,
    state,
    tg_user_id: int,
) -> None:
    await _open_own_wizard(session_factory, state, tg_user_id)

    message = _message("Экономика", tg_user_id)
    await handlers_topics.receive_name(message, state)
    assert state.state == CustomTopicStates.waiting_description

    message = _message(DESCRIPTION, tg_user_id)
    await handlers_topics.receive_description(message, state)
    assert state.state == CustomTopicStates.choosing_scope


async def _advance_keys_and_strictness(
    state,
    tg_user_id: int,
    *,
    strictness: str = "norm",
) -> None:
    callback = _callback(kb.TOPIC_KEYS_CONTINUE, tg_user_id)
    await handlers_topics.keywords_continue(callback, state)
    assert state.state == CustomTopicStates.choosing_strictness

    callback = _callback(f"{kb.TOPIC_STRICT_PREFIX}{strictness}", tg_user_id)
    await handlers_topics.choose_strictness(callback, state)
    assert state.state == CustomTopicStates.preview


def test_main_menu_has_my_topics_for_owner_and_admin():
    owner = {
        "channel": SimpleNamespace(id=1, title="Test", username="test"),
        "role": "owner",
        "settings": SimpleNamespace(sleep_enabled=0),
        "notifications_enabled": False,
    }
    admin = dict(owner, role="admin")

    assert MENU_MY_TOPICS in _callbacks(main_menu_keyboard(owner))
    assert MENU_MY_TOPICS in _callbacks(main_menu_keyboard(admin))


@pytest.mark.asyncio
async def test_topics_list_shows_counter_status_and_access(
    session_factory,
    make_channel,
    monkeypatch,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=970001,
            tg_channel_id=-100970000001,
        )
        topic_id = await repos.create_custom_topic(
            session,
            channel_id=channel.id,
            created_by_client_id=channel.created_by_client_id,
            name="Экономика",
            description=DESCRIPTION,
            scope_mode="broad",
            status="active",
        )
        russia_id = await session.scalar(
            select(m.Topic.id).where(m.Topic.code == "russia")
        )
        await repos.set_custom_topic_topics(session, topic_id, [russia_id])
        await session.commit()

    monkeypatch.setattr(
        handlers_topics,
        "session_factory",
        session_factory,
    )
    callback = _callback(MENU_MY_TOPICS, 970001)
    state = FakeState()

    await handlers_topics.open_topics(callback, state)

    text = callback.message.edit_text.await_args.args[0]
    keyboard = callback.message.edit_text.await_args.kwargs["reply_markup"]
    assert "Мои темы" in text
    assert "Своих тем: 1 из 10 · Из шаблонов: 0" in text
    assert "Экономика" in text
    assert "активна" in text
    assert "broad" in text
    assert "нет данных" in text
    assert kb.TOPIC_CREATE in _callbacks(keyboard)
    assert f"{kb.TOPIC_OPEN_PREFIX}{topic_id}" in _callbacks(keyboard)


@pytest.mark.asyncio
async def test_admin_can_open_topics(
    session_factory,
    make_channel,
    make_client,
    make_membership,
    monkeypatch,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=970002,
            tg_channel_id=-100970000002,
        )
        admin_id = await make_client(session, tg_user_id=970003)
        await make_membership(
            session,
            channel.id,
            admin_id,
            role="admin",
        )
        await session.commit()

    monkeypatch.setattr(
        handlers_topics,
        "session_factory",
        session_factory,
    )
    callback = _callback(MENU_MY_TOPICS, 970003)
    state = FakeState()

    await handlers_topics.open_topics(callback, state)

    text = callback.message.edit_text.await_args.args[0]
    assert "Мои темы" in text
    assert "администратор" in text
    assert "Своих тем: 0 из 10 · Из шаблонов: 0" in text


@pytest.mark.asyncio
async def test_broken_templates_file_does_not_break_topics_list(
    session_factory,
    make_channel,
    monkeypatch,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=970102,
            tg_channel_id=-100970000102,
        )
        await session.commit()

    def broken_loader():
        raise handlers_topics.TopicTemplateError("битый YAML")

    monkeypatch.setattr(
        handlers_topics,
        "load_topic_templates",
        broken_loader,
    )
    monkeypatch.setattr(
        handlers_topics,
        "session_factory",
        session_factory,
    )
    callback = _callback(MENU_MY_TOPICS, 970102)
    state = FakeState()

    await handlers_topics.open_topics(callback, state)

    text = callback.message.edit_text.await_args.args[0]
    assert "Мои темы" in text
    assert "Шаблоны тем временно недоступны" in text


@pytest.mark.asyncio
async def test_add_template_creates_active_topic_without_llm(
    session_factory,
    make_channel,
    monkeypatch,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=970100,
            tg_channel_id=-100970000100,
        )
        await session.commit()
        channel_id = channel.id

    keyword_mock = AsyncMock()
    monkeypatch.setattr(
        handlers_topics,
        "generate_topic_keywords",
        keyword_mock,
    )
    monkeypatch.setattr(
        handlers_topics,
        "session_factory",
        session_factory,
    )
    state = FakeState()
    callback = _callback(
        f"{kb.TOPIC_TEMPLATE_ADD_PREFIX}tech_ai",
        970100,
    )

    await handlers_topics.add_topic_template(callback, state)

    keyword_mock.assert_not_awaited()
    async with session_factory() as session:
        topic = await session.scalar(
            select(m.CustomTopic).where(
                m.CustomTopic.channel_id == channel_id
            )
        )
        assert topic is not None
        rubric_codes = [
            rubric.code
            for rubric in await repos.list_custom_topic_topics(
                session,
                topic.id,
            )
        ]
    assert topic.template_code == "tech_ai"
    assert topic.name == "Технологии и ИИ"
    assert topic.status == "active"
    assert topic.version == 1
    assert topic.scope_mode == "broad"
    assert topic.include_keywords
    assert rubric_codes == ["science"]

    text = callback.message.edit_text.await_args.args[0]
    assert "🏷 шаблон" in text
    assert "Тема добавлена" in callback.answer.await_args.args[0]

    duplicate = _callback(
        f"{kb.TOPIC_TEMPLATE_ADD_PREFIX}tech_ai",
        970100,
    )
    await handlers_topics.add_topic_template(duplicate, state)

    async with session_factory() as session:
        count = await session.scalar(
            select(func.count(m.CustomTopic.id)).where(
                m.CustomTopic.channel_id == channel_id
            )
        )
    assert count == 1
    assert "уже добавлен" in duplicate.answer.await_args.args[0]

    template_list = _callback(kb.TOPIC_CREATE_TEMPLATE, 970100)
    await handlers_topics.create_topic_template(template_list, state)
    list_text = template_list.message.edit_text.await_args.args[0]
    list_callbacks = _callbacks(
        template_list.message.edit_text.await_args.kwargs["reply_markup"]
    )
    assert "✅ добавлена" in list_text
    assert kb.TOPIC_TEMPLATE_ADDED in list_callbacks
    assert f"{kb.TOPIC_TEMPLATE_ADD_PREFIX}tech_ai" not in list_callbacks


@pytest.mark.asyncio
async def test_template_is_available_when_own_topic_limit_is_reached(
    session_factory,
    make_channel,
    monkeypatch,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=970101,
            tg_channel_id=-100970000101,
        )
        for index in range(repos.CUSTOM_TOPICS_LIMIT):
            await repos.create_custom_topic(
                session,
                channel_id=channel.id,
                created_by_client_id=channel.created_by_client_id,
                name=f"Своя тема {index}",
                description=DESCRIPTION,
                scope_mode="all",
                status="active",
            )
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(
        handlers_topics,
        "session_factory",
        session_factory,
    )
    state = FakeState()
    choice = _callback(kb.TOPIC_CREATE, 970101)
    await handlers_topics.create_topic(choice, state)

    callbacks = _callbacks(
        choice.message.edit_text.await_args.kwargs["reply_markup"]
    )
    assert kb.TOPIC_CREATE_TEMPLATE in callbacks
    assert kb.TOPIC_CREATE_OWN not in callbacks

    own = _callback(kb.TOPIC_CREATE_OWN, 970101)
    await handlers_topics.create_topic_own(own, state)
    assert "Лимит своих тем" in own.answer.await_args.args[0]
    assert state.state is None

    add = _callback(f"{kb.TOPIC_TEMPLATE_ADD_PREFIX}economy_finance", 970101)
    await handlers_topics.add_topic_template(add, state)

    async with session_factory() as session:
        topics = list(
            await session.scalars(
                select(m.CustomTopic).where(
                    m.CustomTopic.channel_id == channel_id
                )
            )
        )
    assert sum(1 for topic in topics if topic.template_code is None) == (
        repos.CUSTOM_TOPICS_LIMIT
    )
    assert sum(1 for topic in topics if topic.template_code is not None) == 1


@pytest.mark.asyncio
async def test_description_too_short_is_rejected(
    session_factory,
    make_channel,
    make_grouped_news,
    monkeypatch,
):
    await _setup_event(
        session_factory,
        make_channel,
        make_grouped_news,
        tg_user_id=970004,
        tg_channel_id=-100970000004,
    )
    monkeypatch.setattr(
        handlers_topics,
        "session_factory",
        session_factory,
    )
    state = FakeState()
    await _open_own_wizard(session_factory, state, 970004)

    await handlers_topics.receive_name(_message("Экономика", 970004), state)
    message = _message("Слишком общо", 970004)
    await handlers_topics.receive_description(message, state)

    text = message.answer.await_args.args[0]
    assert "слишком общо" in text.lower()
    assert state.state == CustomTopicStates.waiting_description


@pytest.mark.asyncio
async def test_full_create_wizard_preview_feedback_and_save(
    session_factory,
    make_channel,
    make_grouped_news,
    monkeypatch,
):
    channel_id, group_id, _owner_id = await _setup_event(
        session_factory,
        make_channel,
        make_grouped_news,
        tg_user_id=970010,
        tg_channel_id=-100970000010,
    )
    keyword_llm = FakeKeywordLLM(_keyword_reply())
    routing_llm = EchoRoutingLLM()
    monkeypatch.setattr(
        handlers_topics,
        "session_factory",
        session_factory,
    )
    monkeypatch.setattr(
        handlers_topics,
        "build_generator_client",
        lambda: keyword_llm,
    )
    monkeypatch.setattr(
        handlers_topics,
        "build_grouper_client",
        lambda: routing_llm,
    )
    state = FakeState()
    await _start_wizard(session_factory, state, 970010)

    scope = _callback(kb.TOPIC_SCOPE_ALL, 970010)
    await handlers_topics.choose_scope_all(scope, state)
    assert state.state == CustomTopicStates.choosing_keywords
    assert "ключевая ставка" in _texts(scope)[-1]
    assert keyword_llm.kwargs["json_mode"] is True

    await _advance_keys_and_strictness(state, 970010)

    preview_texts = []
    # The strictness callback owns the preview messages in the test.
    strict = _callback(f"{kb.TOPIC_STRICT_PREFIX}norm", 970010)
    await handlers_topics.choose_strictness(strict, state)
    preview_texts.extend(_texts(strict))

    async with session_factory() as session:
        decisions = await session.scalar(
            select(func.count(m.GroupedNewsCustomTopic.id))
        )
    assert decisions == 0
    assert any("ЦБ повысил ключевую ставку" in text for text in preview_texts)
    assert any("точное совпадение" in text for text in preview_texts)
    assert any("1 из 20" in text for text in preview_texts)

    bad = _callback(kb.TOPIC_PREVIEW_BAD, 970010)
    await handlers_topics.preview_mark_bad(bad, state)
    assert state.state == CustomTopicStates.waiting_feedback_numbers
    feedback_message = _message("1", 970010)
    await handlers_topics.receive_feedback_numbers(feedback_message, state)
    assert state.state == CustomTopicStates.preview
    assert state.data["pending_feedback"] == [group_id]

    save = _callback(kb.TOPIC_PREVIEW_SAVE, 970010)
    await handlers_topics.preview_save(save, state)

    async with session_factory() as session:
        topic = await session.scalar(
            select(m.CustomTopic).where(
                m.CustomTopic.channel_id == channel_id
            )
        )
        feedback = list(
            (
                await session.scalars(select(m.CustomTopicFeedback))
            ).all()
        )
    assert topic is not None
    assert topic.status == "active"
    assert topic.version == 1
    assert topic.name == "Экономика"
    assert topic.scope_mode == "all"
    assert feedback[0].grouped_news_id == group_id
    assert feedback[0].label == "irrelevant"
    assert save.answer.await_args.args[0] == "Тема сохранена"


@pytest.mark.asyncio
async def test_broad_scope_requires_warning_and_filters_events(
    session_factory,
    make_channel,
    make_grouped_news,
    monkeypatch,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=970020,
            tg_channel_id=-100970000020,
        )
        russia_event = await make_grouped_news(
            session,
            topic_code="russia",
            title="ЦБ повысил ключевую ставку",
        )
        economics_event = await make_grouped_news(
            session,
            topic_code="economics",
            title="Ключевая ставка и рынки",
        )
        await _add_event_history(
            session,
            russia_event.id,
            "ЦБ повысил ключевую ставку",
            "Ключевая ставка выросла",
        )
        await _add_event_history(
            session,
            economics_event.id,
            "Ключевая ставка и рынки",
            "Ключевая ставка выросла",
        )
        await session.commit()
        russia_id = await session.scalar(
            select(m.Topic.id).where(m.Topic.code == "russia")
        )

    keyword_llm = FakeKeywordLLM(_keyword_reply())
    routing_llm = EchoRoutingLLM()
    monkeypatch.setattr(
        handlers_topics,
        "session_factory",
        session_factory,
    )
    monkeypatch.setattr(
        handlers_topics,
        "build_generator_client",
        lambda: keyword_llm,
    )
    monkeypatch.setattr(
        handlers_topics,
        "build_grouper_client",
        lambda: routing_llm,
    )
    state = FakeState()
    await _start_wizard(session_factory, state, 970020)

    scope = _callback(kb.TOPIC_SCOPE_BROAD, 970020)
    await handlers_topics.choose_scope_broad(scope, state)
    assert state.state == CustomTopicStates.choosing_broad_topics
    assert "наследование меток" in _texts(scope)[-1]

    toggle = _callback(f"{kb.TOPIC_BROAD_PREFIX}{russia_id}", 970020)
    await handlers_topics.toggle_broad_topic(toggle, state)
    done = _callback(kb.TOPIC_BROAD_DONE, 970020)
    await handlers_topics.broad_topics_done(done, state)
    assert state.state == CustomTopicStates.choosing_keywords
    assert state.data["scope_mode"] == "broad"
    assert state.data["broad_topic_ids"] == [russia_id]

    await _advance_keys_and_strictness(state, 970020)
    # _advance_keys_and_strictness creates its own preview callback, so
    # render again to inspect this test's messages.
    strict = _callback(f"{kb.TOPIC_STRICT_PREFIX}wider", 970020)
    await handlers_topics.choose_strictness(strict, state)
    texts = _texts(strict)
    assert any("ЦБ повысил ключевую ставку" in text for text in texts)
    assert not any("Ключевая ставка и рынки" in text for text in texts)

    save = _callback(kb.TOPIC_PREVIEW_SAVE, 970020)
    await handlers_topics.preview_save(save, state)
    async with session_factory() as session:
        topic = await session.scalar(select(m.CustomTopic))
        rubric_ids = await repos.list_custom_topic_topics(session, topic.id)
    assert topic.version == 1
    assert topic.scope_mode == "broad"
    assert [rubric.id for rubric in rubric_ids] == [russia_id]


@pytest.mark.asyncio
async def test_strictness_filters_llm_verdict_in_preview(
    session_factory,
    make_channel,
    make_grouped_news,
    monkeypatch,
):
    await _setup_event(
        session_factory,
        make_channel,
        make_grouped_news,
        tg_user_id=970030,
        tg_channel_id=-100970000030,
    )
    keyword_llm = FakeKeywordLLM(_keyword_reply())
    routing_llm = EchoRoutingLLM(
        relevance="exact",
        confidence="medium",
    )
    monkeypatch.setattr(
        handlers_topics,
        "session_factory",
        session_factory,
    )
    monkeypatch.setattr(
        handlers_topics,
        "build_generator_client",
        lambda: keyword_llm,
    )
    monkeypatch.setattr(
        handlers_topics,
        "build_grouper_client",
        lambda: routing_llm,
    )
    state = FakeState()
    await _start_wizard(session_factory, state, 970030)
    await handlers_topics.choose_scope_all(
        _callback(kb.TOPIC_SCOPE_ALL, 970030),
        state,
    )
    await handlers_topics.keywords_continue(
        _callback(kb.TOPIC_KEYS_CONTINUE, 970030),
        state,
    )
    strict = _callback(f"{kb.TOPIC_STRICT_PREFIX}narrower", 970030)
    await handlers_topics.choose_strictness(strict, state)

    texts = _texts(strict)
    assert any("0 из 20" in text for text in texts)
    assert not any("ЦБ повысил ключевую ставку" in text for text in texts)


@pytest.mark.asyncio
async def test_invalid_keyword_json_falls_back_to_manual_input(
    session_factory,
    make_channel,
    make_grouped_news,
    monkeypatch,
):
    await _setup_event(
        session_factory,
        make_channel,
        make_grouped_news,
        tg_user_id=970040,
        tg_channel_id=-100970000040,
    )
    keyword_llm = FakeKeywordLLM("not json")
    monkeypatch.setattr(
        handlers_topics,
        "session_factory",
        session_factory,
    )
    monkeypatch.setattr(
        handlers_topics,
        "build_generator_client",
        lambda: keyword_llm,
    )
    state = FakeState()
    await _start_wizard(session_factory, state, 970040)

    scope = _callback(kb.TOPIC_SCOPE_ALL, 970040)
    await handlers_topics.choose_scope_all(scope, state)
    assert state.state == CustomTopicStates.waiting_keywords_edit
    assert "вручную" in _texts(scope)[-1]

    message = _message(
        "включить: ключевая ставка, ЦБ\n"
        "синонимы: регулятор\n"
        "исключить: спорт",
        970040,
    )
    await handlers_topics.receive_keywords(message, state)
    assert state.state == CustomTopicStates.choosing_keywords
    text = message.answer.await_args.args[0]
    assert "Включить" in text
    assert "ключевая ставка" in text
    assert "регулятор" in text
    assert "спорт" in text


@pytest.mark.asyncio
async def test_topic_card_shows_quality_metrics(
    session_factory,
    make_channel,
    make_grouped_news,
    monkeypatch,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=970050,
            tg_channel_id=-100970000050,
        )
        group = await make_grouped_news(
            session,
            title="Событие с темой",
        )
        topic_id = await repos.create_custom_topic(
            session,
            channel_id=channel.id,
            created_by_client_id=channel.created_by_client_id,
            name="Экономика",
            description=DESCRIPTION,
            scope_mode="all",
            status="active",
        )
        await repos.upsert_grouped_news_custom_topics(
            session,
            [
                {
                    "grouped_news_id": group.id,
                    "custom_topic_id": topic_id,
                    "relevance": "exact",
                    "confidence": "high",
                    "reason": "ok",
                    "matcher": "llm",
                    "topic_version": 1,
                    "matcher_version": "llm_v1",
                    "decided_at": utcnow(),
                }
            ],
        )
        await repos.add_custom_topic_feedback(
            session,
            custom_topic_id=topic_id,
            client_id=channel.created_by_client_id,
            grouped_news_id=group.id,
        )
        await repos.mark_group_consumed(
            session,
            channel.id,
            group.id,
        )
        await session.commit()

    monkeypatch.setattr(
        handlers_topics,
        "session_factory",
        session_factory,
    )
    callback = _callback(f"{kb.TOPIC_OPEN_PREFIX}{topic_id}", 970050)
    state = FakeState()

    await handlers_topics.open_topic(callback, state)

    text = callback.message.edit_text.await_args.args[0]
    assert "Совпадений:</b> 1" in text
    assert "Отмечено неверными:</b> 1" in text
    assert "Доставлено постов (примерно):</b> 1" in text
    assert "Последнее совпадение:" in text


@pytest.mark.asyncio
async def test_pause_and_resume_topic(
    session_factory,
    make_channel,
    monkeypatch,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=970060,
            tg_channel_id=-100970000060,
        )
        topic_id = await repos.create_custom_topic(
            session,
            channel_id=channel.id,
            created_by_client_id=channel.created_by_client_id,
            name="Экономика",
            description=DESCRIPTION,
            scope_mode="all",
            status="active",
        )
        await session.commit()

    monkeypatch.setattr(
        handlers_topics,
        "session_factory",
        session_factory,
    )
    state = FakeState()
    pause = _callback(f"{kb.TOPIC_PAUSE_PREFIX}{topic_id}", 970060)
    await handlers_topics.toggle_topic_status(pause, state)

    async with session_factory() as session:
        topic = await repos.get_custom_topic(session, topic_id)
    assert topic.status == "paused"
    assert "на паузе" in pause.answer.await_args.args[0]
    assert "не участвует в роутинге" in _texts(pause)[-1]

    resume = _callback(f"{kb.TOPIC_PAUSE_PREFIX}{topic_id}", 970060)
    await handlers_topics.toggle_topic_status(resume, state)
    async with session_factory() as session:
        topic = await repos.get_custom_topic(session, topic_id)
    assert topic.status == "active"
    assert "снова активна" in resume.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_edit_topic_raises_version(
    session_factory,
    make_channel,
    monkeypatch,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=970070,
            tg_channel_id=-100970000070,
        )
        topic_id = await repos.create_custom_topic(
            session,
            channel_id=channel.id,
            created_by_client_id=channel.created_by_client_id,
            name="Старое имя",
            description=DESCRIPTION,
            scope_mode="all",
            status="active",
        )
        await session.commit()

    monkeypatch.setattr(
        handlers_topics,
        "session_factory",
        session_factory,
    )
    state = FakeState()
    edit = _callback(f"{kb.TOPIC_EDIT_PREFIX}{topic_id}", 970070)
    await handlers_topics.edit_topic(edit, state)
    assert state.state == CustomTopicStates.waiting_name
    assert "Текущее название" in _texts(edit)[-1]
    assert state.data["mode"] == "edit"

    data = state.data
    data.update(
        name="Новое имя",
        description=DESCRIPTION + " Дополнение.",
        scope_mode="all",
        broad_topic_ids=[],
        include_keywords=["ключевая ставка"],
        synonyms=["ЦБ"],
        exclude_keywords=[],
        strictness="norm",
    )
    state.data = data
    state.state = CustomTopicStates.preview
    save = _callback(kb.TOPIC_PREVIEW_SAVE, 970070)
    await handlers_topics.preview_save(save, state)

    async with session_factory() as session:
        topic = await repos.get_custom_topic(session, topic_id)
    assert topic.name == "Новое имя"
    assert topic.version == 2
    assert topic.status == "active"


@pytest.mark.asyncio
async def test_delete_topic_removes_related_rows(
    session_factory,
    make_channel,
    make_grouped_news,
    monkeypatch,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=970080,
            tg_channel_id=-100970000080,
        )
        group = await make_grouped_news(
            session,
            title="Событие темы",
        )
        topic_id = await repos.create_custom_topic(
            session,
            channel_id=channel.id,
            created_by_client_id=channel.created_by_client_id,
            name="Экономика",
            description=DESCRIPTION,
            scope_mode="broad",
            status="active",
        )
        russia_id = await session.scalar(
            select(m.Topic.id).where(m.Topic.code == "russia")
        )
        await repos.set_custom_topic_topics(
            session,
            topic_id,
            [russia_id],
        )
        await repos.upsert_grouped_news_custom_topics(
            session,
            [
                {
                    "grouped_news_id": group.id,
                    "custom_topic_id": topic_id,
                    "relevance": "exact",
                    "confidence": "high",
                    "reason": "ok",
                    "matcher": "llm",
                    "topic_version": 2,
                    "matcher_version": "llm_v1",
                    "decided_at": utcnow(),
                }
            ],
        )
        await repos.add_custom_topic_feedback(
            session,
            custom_topic_id=topic_id,
            client_id=channel.created_by_client_id,
            grouped_news_id=group.id,
        )
        await session.commit()

    monkeypatch.setattr(
        handlers_topics,
        "session_factory",
        session_factory,
    )
    state = FakeState()
    prompt = _callback(f"{kb.TOPIC_DELETE_PREFIX}{topic_id}", 970080)
    await handlers_topics.delete_topic(prompt, state)
    assert state.state == CustomTopicStates.confirming_delete
    assert "больше не будут маршрутизироваться" in _texts(prompt)[-1]

    confirm = _callback(
        f"{kb.TOPIC_DELETE_CONFIRM_PREFIX}{topic_id}",
        970080,
    )
    await handlers_topics.confirm_delete_topic(confirm, state)

    async with session_factory() as session:
        count_topic = await session.scalar(
            select(func.count(m.CustomTopic.id))
        )
        count_topics = await session.scalar(
            select(func.count(m.CustomTopicTopic.id))
        )
        count_decisions = await session.scalar(
            select(func.count(m.GroupedNewsCustomTopic.id))
        )
        count_feedback = await session.scalar(
            select(func.count(m.CustomTopicFeedback.id))
        )
    assert count_topic == 0
    assert count_topics == 0
    assert count_decisions == 0
    assert count_feedback == 0
    assert "больше не маршрутизируются" in confirm.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_verify_candidates_is_read_only(
    session_factory,
    make_channel,
    make_grouped_news,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=970090,
            tg_channel_id=-100970000090,
        )
        topic_id = await repos.create_custom_topic(
            session,
            channel_id=channel.id,
            created_by_client_id=channel.created_by_client_id,
            name="Экономика",
            description=DESCRIPTION,
            scope_mode="all",
            include_keywords=["ключевая ставка"],
            status="active",
        )
        group = await make_grouped_news(
            session,
            title="ЦБ повысил ключевую ставку",
        )
        topic = await repos.get_custom_topic(session, topic_id)
        await session.commit()
        event = SimpleNamespace(id=group.id, title=group.title)

    llm = EchoRoutingLLM()
    matches = await verify_candidates(
        llm,
        [topic],
        [event],
        {group.id: ["Ключевая ставка выросла"]},
        {(group.id, topic.id)},
    )

    assert len(matches) == 1
    assert matches[0].relevance == "exact"
    assert llm.kwargs["json_mode"] is True
    async with session_factory() as session:
        count = await session.scalar(
            select(func.count(m.GroupedNewsCustomTopic.id))
        )
    assert count == 0

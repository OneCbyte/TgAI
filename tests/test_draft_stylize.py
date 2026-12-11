from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select

from bot import handlers_drafts
from bot.keyboards_draft import draft_keyboard
from bot.previews import fanout_draft_preview
from db import models as m
from db import repos
from gen.generate import STYLIZE_PRIORITY_PROMPT


class FakeStylizeLLM:
    model = "test-model"

    def __init__(self, reply: str = "STYLIZED TEXT") -> None:
        self.reply = reply
        self.messages = []

    async def chat(self, messages, **kwargs):
        self.messages = messages
        return self.reply


def _keyboard_callbacks(keyboard) -> list[str]:
    return [
        button.callback_data
        for row in keyboard.inline_keyboard
        for button in row
    ]


def test_manual_stylize_client_never_falls_back_to_mock(monkeypatch):
    monkeypatch.setattr(
        handlers_drafts.settings,
        "deepseek_generator_api_key",
        "test-key",
    )
    monkeypatch.setattr(
        handlers_drafts.settings,
        "deepseek_api_key",
        "",
    )

    client = handlers_drafts._make_llm_client()

    assert client.__class__.__name__ == "DeepSeekClient"
    assert client.api_key == "test-key"


def test_manual_stylize_client_requires_api_key(monkeypatch):
    monkeypatch.setattr(
        handlers_drafts.settings,
        "deepseek_generator_api_key",
        "",
    )
    monkeypatch.setattr(
        handlers_drafts.settings,
        "deepseek_api_key",
        "",
    )

    with pytest.raises(RuntimeError, match="DEEPSEEK_GENERATOR_API_KEY"):
        handlers_drafts._make_llm_client()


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


def test_stylize_button_only_for_manual_drafts():
    manual = draft_keyboard(1, allow_stylize=True)
    generated = draft_keyboard(1)

    assert "draft:stylize:1" in _keyboard_callbacks(manual)
    assert "draft:stylize:1" not in _keyboard_callbacks(generated)


def test_restore_button_only_with_original_text():
    with_restore = draft_keyboard(1, allow_stylize=True, allow_restore=True)
    without_restore = draft_keyboard(1, allow_stylize=True)

    assert "draft:restore:1" in _keyboard_callbacks(with_restore)
    assert "draft:restore:1" not in _keyboard_callbacks(without_restore)


@pytest.mark.asyncio
async def test_manual_draft_stylize_uses_memory_group_without_persist(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 970001
    original_text = "Первый абзац\n\nРучной текст для стилизации"
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100970000001,
        )
        draft_id = await repos.create_draft(
            session,
            channel.id,
            None,
            original_text,
            source="manual",
        )
        persona = await repos.get_prompt_block_by_code(
            session,
            "persona",
            "zek",
        )
        assert persona is not None
        await repos.set_channel_prompt_block(
            session,
            channel.id,
            "persona",
            persona.id,
        )
        await session.commit()

    refresh = AsyncMock()
    fake_llm = FakeStylizeLLM()
    monkeypatch.setattr(handlers_drafts, "session_factory", session_factory)
    monkeypatch.setattr(
        handlers_drafts,
        "_make_llm_client",
        lambda: fake_llm,
    )
    monkeypatch.setattr(handlers_drafts, "refresh_draft_previews", refresh)

    callback = _callback(f"draft:stylize:{draft_id}", tg_user_id)
    await handlers_drafts.stylize_draft(callback, AsyncMock())

    async with session_factory() as session:
        draft = await repos.get_draft(session, draft_id)
        group_count = await session.scalar(
            select(func.count(m.GroupedNews.id))
        )
        source_count = await session.scalar(
            select(func.count(m.GroupedNewsSource.id))
        )
        assert draft is not None
        draft_text = draft.text
        draft_version = draft.version
        draft_meta = draft.generation_meta
        draft_group_id = draft.grouped_news_id

    user_content = fake_llm.messages[1]["content"]
    system_content = fake_llm.messages[0]["content"]
    assert draft_text == "STYLIZED TEXT"
    assert draft_version == 2
    assert draft_group_id is None
    assert group_count == 0
    assert source_count == 0
    assert draft_meta["mode"] == "manual_stylize"
    assert draft_meta["model"] == "test-model"
    assert draft_meta["persona"]["code"] == "zek"
    assert draft_meta["source_count"] == 1
    assert draft_meta["original_text"] == original_text
    assert "Первый абзац" in user_content
    assert "Тема:" not in user_content
    assert "тюремного жаргона" in system_content
    refresh.assert_awaited_once()
    callback.answer.assert_awaited_once_with("🎨 Стилизую…")


@pytest.mark.asyncio
async def test_manual_stylize_prompt_keeps_author_voice_over_persona(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 970004
    original_text = (
        "Я был на встрече.\n\n"
        "Подробности: https://example.test/author\n\n"
        "Второй абзац."
    )
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100970000004,
        )
        draft_id = await repos.create_draft(
            session,
            channel.id,
            None,
            original_text,
            source="manual",
        )
        persona = await repos.get_prompt_block_by_code(
            session,
            "persona",
            "correspondent",
        )
        assert persona is not None
        await repos.set_channel_prompt_block(
            session,
            channel.id,
            "persona",
            persona.id,
        )
        await session.commit()

    fake_llm = FakeStylizeLLM(original_text)
    monkeypatch.setattr(handlers_drafts, "session_factory", session_factory)
    monkeypatch.setattr(
        handlers_drafts,
        "_make_llm_client",
        lambda: fake_llm,
    )
    monkeypatch.setattr(
        handlers_drafts,
        "refresh_draft_previews",
        AsyncMock(return_value=None),
    )

    callback = _callback(f"draft:stylize:{draft_id}", tg_user_id)
    await handlers_drafts.stylize_draft(callback, AsyncMock())

    system = fake_llm.messages[0]["content"]
    user = fake_llm.messages[1]["content"]
    assert "Не используй местоимение «я»" in system
    assert "Ты — стилист-редактор" in system
    assert "Сохраняй ссылки автора" in system
    assert "Сохраняй логическую структуру исходника" in system
    assert STYLIZE_PRIORITY_PROMPT in system
    assert (
        system.index("Образ автора")
        < system.index(STYLIZE_PRIORITY_PROMPT)
        < system.index("Уложись в")
    )
    assert user == f"Исходный текст:\n{original_text}\n"
    assert "https://example.test/author" in user
    assert "Второй абзац." in user


@pytest.mark.asyncio
async def test_manual_draft_repeated_stylize_uses_original_text(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 970002
    original_text = "Исходный текст без искажений"
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100970000002,
        )
        draft_id = await repos.create_draft(
            session,
            channel.id,
            None,
            original_text,
            source="manual",
        )
        await session.commit()

    refreshes = 0
    llm_one = FakeStylizeLLM("Первый стиль")
    llm_two = FakeStylizeLLM("Второй стиль")
    clients = iter([llm_one, llm_two])

    async def refresh(*args, **kwargs):
        nonlocal refreshes
        refreshes += 1

    monkeypatch.setattr(handlers_drafts, "session_factory", session_factory)
    monkeypatch.setattr(
        handlers_drafts,
        "_make_llm_client",
        lambda: next(clients),
    )
    monkeypatch.setattr(handlers_drafts, "refresh_draft_previews", refresh)

    callback = _callback(f"draft:stylize:{draft_id}", tg_user_id)
    await handlers_drafts.stylize_draft(callback, AsyncMock())
    await handlers_drafts.stylize_draft(callback, AsyncMock())

    second_user_content = llm_two.messages[1]["content"]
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
        assert draft.generation_meta["original_text"] == original_text
        assert draft.grouped_news_id is None

    assert group_count == 0
    assert source_count == 0
    assert original_text in second_user_content
    assert "Первый стиль" not in second_user_content
    assert refreshes == 2


@pytest.mark.asyncio
async def test_manual_stylize_works_without_channel_topics(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 970003
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100970000003,
        )
        draft_id = await repos.create_draft(
            session,
            channel.id,
            None,
            "Текст без топиков канала",
            source="manual",
        )
        await session.commit()

    monkeypatch.setattr(handlers_drafts, "session_factory", session_factory)
    monkeypatch.setattr(
        handlers_drafts,
        "_make_llm_client",
        lambda: FakeStylizeLLM("Готовый текст"),
    )
    monkeypatch.setattr(
        handlers_drafts,
        "refresh_draft_previews",
        AsyncMock(return_value=None),
    )

    callback = _callback(f"draft:stylize:{draft_id}", tg_user_id)
    await handlers_drafts.stylize_draft(callback, AsyncMock())

    async with session_factory() as session:
        draft = await repos.get_draft(session, draft_id)
        assert draft is not None
        assert draft.text == "Готовый текст"
        assert draft.generation_meta["original_text"] == (
            "Текст без топиков канала"
        )


@pytest.mark.asyncio
async def test_restore_original_text_restores_and_refreshes(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 970004
    original_text = "Верни меня как было"
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100970000004,
        )
        draft_id = await repos.create_draft(
            session,
            channel.id,
            None,
            original_text,
            source="manual",
        )
        await session.commit()

    refresh = AsyncMock(return_value=None)
    monkeypatch.setattr(handlers_drafts, "session_factory", session_factory)
    monkeypatch.setattr(
        handlers_drafts,
        "_make_llm_client",
        lambda: FakeStylizeLLM("Стилизованный текст"),
    )
    monkeypatch.setattr(handlers_drafts, "refresh_draft_previews", refresh)

    stylize_callback = _callback(f"draft:stylize:{draft_id}", tg_user_id)
    await handlers_drafts.stylize_draft(stylize_callback, AsyncMock())

    restore_callback = _callback(f"draft:restore:{draft_id}", tg_user_id)
    await handlers_drafts.restore_original_text(restore_callback, AsyncMock())

    async with session_factory() as session:
        draft = await repos.get_draft(session, draft_id)
        assert draft is not None
        assert draft.text == original_text
        assert draft.version == 3
        assert draft.generation_meta["original_text"] == original_text
        assert draft.generation_meta["mode"] == "manual_stylize"

    assert refresh.await_count == 2
    restore_callback.answer.assert_awaited_once_with(
        "↩️ Возвращаю исходный текст…"
    )


@pytest.mark.asyncio
async def test_preview_has_restore_button_after_stylize(
    session_factory,
    make_channel,
    make_draft,
    mock_bot,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=970005,
            tg_channel_id=-100970000005,
        )
        draft = await make_draft(session, channel.id, source="manual")
        draft.generation_meta = {
            "original_text": "Исходный текст",
            "mode": "manual_stylize",
        }
        await session.commit()
        draft_id = draft.id
        channel_title = channel.title

    async with session_factory() as session:
        sent = await fanout_draft_preview(
            mock_bot,
            session,
            draft_id,
            "Стилизованный текст",
            2,
            channel_title,
        )
        await session.commit()

    assert sent == 1
    keyboard = mock_bot.send_message.await_args.kwargs["reply_markup"]
    assert "draft:restore:{}".format(draft_id) in _keyboard_callbacks(keyboard)

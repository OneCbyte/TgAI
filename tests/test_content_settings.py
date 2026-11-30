from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bot import handlers_content, handlers_settings
from bot.states import SettingsStates
from bot.keyboards import (
    collect_interval_keyboard,
    emotion_keyboard,
    generate_batch_keyboard,
    generate_interval_keyboard,
    length_keyboard,
    source_links_keyboard,
    style_keyboard,
)
from db import repos
from gen.generate import (
    generate_post,
    generate_post_from_group,
    resolve_max_chars,
    utf16_len,
)
from llm.mock import MockLLMClient


class FakeLLM:
    def __init__(self, reply: str):
        self.reply = reply
        self.messages = []

    async def chat(self, messages, **kwargs):
        self.messages = messages
        return self.reply


def _callbacks(keyboard):
    return [
        button.callback_data
        for row in keyboard.inline_keyboard
        for button in row
    ]


def _callback(data: str, user_id: int):
    return SimpleNamespace(
        data=data,
        from_user=SimpleNamespace(id=user_id, username=None, first_name="A"),
        message=SimpleNamespace(
            chat=SimpleNamespace(id=user_id),
            answer=AsyncMock(),
            edit_text=AsyncMock(),
            edit_reply_markup=AsyncMock(),
        ),
        answer=AsyncMock(),
    )


def test_interval_keyboards_mark_current_and_have_next():
    collect = collect_interval_keyboard(300)
    collect_texts = [row[0].text for row in collect.inline_keyboard]
    assert collect_texts[2] == "✅ 5 мин"
    assert sum(text.startswith("✅") for text in collect_texts) == 1
    assert collect.inline_keyboard[2][0].callback_data == "cint:300"
    assert collect.inline_keyboard[-1][0].text == "Далее ➡️"
    assert collect.inline_keyboard[-1][0].callback_data == "cint:done"

    generate = generate_interval_keyboard(1800)
    generate_texts = [row[0].text for row in generate.inline_keyboard]
    assert generate_texts[3] == "✅ 30 мин"
    assert sum(text.startswith("✅") for text in generate_texts) == 1
    assert generate.inline_keyboard[3][0].callback_data == "gint:1800"
    assert generate.inline_keyboard[-1][0].text == "Далее ➡️"
    assert generate.inline_keyboard[-1][0].callback_data == "gint:done"

    fast = generate_interval_keyboard(120)
    assert fast.inline_keyboard[0][0].text == "✅ 2 мин"
    assert fast.inline_keyboard[0][0].callback_data == "gint:120"


class FakeSettingsState:
    def __init__(self, data=None):
        self.data = data or {}
        self.state = None

    async def get_data(self):
        return dict(self.data)

    async def update_data(self, **kwargs):
        self.data.update(kwargs)

    async def set_state(self, state):
        self.state = state


@pytest.mark.asyncio
async def test_settings_generation_interval_advances_to_batch():
    state = FakeSettingsState(
        {"channel_label": "Test", "generate_batch_size": 4}
    )
    callback = _callback("gint:done", 1)

    await handlers_settings.choose_generate_interval(callback, state)

    assert state.state == SettingsStates.choosing_generate_batch
    keyboard = callback.message.edit_reply_markup.await_args.kwargs[
        "reply_markup"
    ]
    assert any(
        row[0].text == "✅ 4" for row in keyboard.inline_keyboard
    )


@pytest.mark.asyncio
async def test_settings_batch_selection_then_mode():
    state = FakeSettingsState({"channel_label": "Test"})

    await handlers_settings.choose_generate_batch(
        _callback("gbatch:3", 1),
        state,
    )
    assert state.data["generate_batch_size"] == 3

    callback = _callback("gbatch:done", 1)
    await handlers_settings.choose_generate_batch(callback, state)
    assert state.state == SettingsStates.choosing_mode


def test_generate_batch_keyboard_marks_current_and_has_next():
    keyboard = generate_batch_keyboard(3)
    texts = [row[0].text for row in keyboard.inline_keyboard]
    assert texts[2] == "✅ 3"
    assert sum(text.startswith("✅") for text in texts) == 1
    assert keyboard.inline_keyboard[2][0].callback_data == "gbatch:3"
    assert keyboard.inline_keyboard[-1][0].text == "Далее ➡️"
    assert keyboard.inline_keyboard[-1][0].callback_data == "gbatch:done"


def test_source_links_keyboard_is_toggle_plus_done():
    off = source_links_keyboard(0)
    assert off.inline_keyboard[0][0].text == "✅ Показывать"
    assert off.inline_keyboard[0][0].callback_data == "slinks:toggle"
    assert off.inline_keyboard[1][0].text == "Готово ➡️"
    assert off.inline_keyboard[1][0].callback_data == "slinks:done"

    on = source_links_keyboard(1)
    assert on.inline_keyboard[0][0].text == "❌ Не показывать"
    assert on.inline_keyboard[0][0].callback_data == "slinks:toggle"


def test_resolve_max_chars():
    assert resolve_max_chars("short", None) == 400
    assert resolve_max_chars("medium", None) == 800
    assert resolve_max_chars("long", None) == 1600
    assert resolve_max_chars("custom", 1234) == 1234
    assert resolve_max_chars("custom", None) == 800


@pytest.mark.asyncio
async def test_generate_post_applies_style_emotion_and_length():
    llm = FakeLLM("x" * 1000)
    cluster = SimpleNamespace(summary="Event", facts=["f1"])

    text = await generate_post(
        cluster,
        llm,
        post_length="short",
        post_style="mixed",
        post_emotion="cheerful",
    )

    system = llm.messages[0]["content"]
    assert "эмоциональный комментарий" in system
    assert "весёлый" in system
    assert "400" in system
    assert utf16_len(text) <= 400


@pytest.mark.asyncio
async def test_generate_post_custom_prompts():
    llm = FakeLLM("post")
    cluster = SimpleNamespace(summary="Event", facts=[])

    await generate_post(
        cluster,
        llm,
        post_style="custom",
        post_style_prompt="МОЙ СТИЛЬ",
        post_emotion="custom",
        post_emotion_prompt="МОЙ ТОН",
    )

    system = llm.messages[0]["content"]
    assert "МОЙ СТИЛЬ" in system
    assert "МОЙ ТОН" in system


@pytest.mark.asyncio
async def test_generate_post_from_group_passes_all_sources():
    llm = FakeLLM("post")
    group = SimpleNamespace(title="Group title")
    sources = [
        SimpleNamespace(
            source_name="Lenta.ru",
            title="Source title",
            body="Source body",
        ),
        SimpleNamespace(
            source_name="РБК",
            title="Second title",
            body="Second body",
        ),
    ]

    await generate_post_from_group(
        group,
        sources,
        "Россия",
        llm,
        post_length="short",
    )

    user = llm.messages[1]["content"]
    assert "Тема: Россия" in user
    assert "Group title" in user
    assert "Lenta.ru" in user
    assert "Source body" in user
    assert "РБК" in user
    assert "Second body" in user


@pytest.mark.asyncio
async def test_mock_llm_uses_group_prompt_title():
    llm = MockLLMClient()
    text = await llm.chat(
        [
            {"role": "system", "content": "system"},
            {
                "role": "user",
                "content": (
                    "Тема: Россия\n\n"
                    "Заголовок новости:\n"
                    "Новая группа\n\n"
                    "Источники:\n"
                    "Источник: Lenta.ru\n"
                    "Текст:\n"
                    "body"
                ),
            },
        ]
    )

    assert "Россия" in text
    assert "Новая группа" in text


def test_style_keyboard_delete_only_for_custom():
    assert "style:delete_custom" in _callbacks(style_keyboard("custom", True))
    assert "style:delete_custom" not in _callbacks(style_keyboard("news", False))


def test_emotion_keyboard_delete_only_for_custom():
    assert "emotion:delete_custom" in _callbacks(
        emotion_keyboard("custom", True)
    )
    assert "emotion:delete_custom" not in _callbacks(
        emotion_keyboard("neutral", False)
    )


def test_length_keyboard_delete_only_for_custom():
    assert "length:delete_custom" in _callbacks(length_keyboard("custom", True))
    assert "length:delete_custom" not in _callbacks(
        length_keyboard("medium", False)
    )


@pytest.mark.asyncio
async def test_save_and_clear_content_settings(session_factory, make_channel):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=960001, tg_channel_id=-100960000001
        )
        await repos.save_settings(
            session,
            channel.id,
            post_length="custom",
            post_length_custom=1234,
            post_style="custom",
            post_style_prompt="STYLE",
            post_emotion="custom",
            post_emotion_prompt="EMO",
        )
        await session.commit()
        settings = await repos.get_channel_settings(session, channel.id)
        assert settings.post_length == "custom"
        assert settings.post_length_custom == 1234
        assert settings.post_style_prompt == "STYLE"
        assert settings.post_emotion_prompt == "EMO"

        await repos.save_settings(
            session,
            channel.id,
            post_length="medium",
            clear_post_length_custom=True,
            post_style="news",
            clear_post_style_prompt=True,
            post_emotion="neutral",
            clear_post_emotion_prompt=True,
        )
        await session.commit()
        await session.refresh(settings)
        assert settings.post_length_custom is None
        assert settings.post_style_prompt is None
        assert settings.post_emotion_prompt is None


@pytest.mark.asyncio
async def test_set_length_preset_saves(
    session_factory, make_channel, monkeypatch
):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=960002, tg_channel_id=-100960000002
        )
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(handlers_content, "session_factory", session_factory)
    callback = _callback("length:set:short", 960002)

    await handlers_content.set_length(callback, AsyncMock())

    async with session_factory() as session:
        settings = await repos.get_channel_settings(session, channel_id)
    assert settings.post_length == "short"


@pytest.mark.asyncio
async def test_delete_custom_length_resets_to_default(
    session_factory, make_channel, monkeypatch
):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=960003, tg_channel_id=-100960000003
        )
        await repos.save_settings(
            session,
            channel.id,
            post_length="custom",
            post_length_custom=500,
        )
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(handlers_content, "session_factory", session_factory)
    callback = _callback("length:delete_custom", 960003)

    await handlers_content.delete_length_custom(callback)

    async with session_factory() as session:
        settings = await repos.get_channel_settings(session, channel_id)
    assert settings.post_length == "medium"
    assert settings.post_length_custom is None


@pytest.mark.asyncio
async def test_receive_custom_length(session_factory, make_channel, monkeypatch):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=960004, tg_channel_id=-100960000004
        )
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(handlers_content, "session_factory", session_factory)
    state = AsyncMock()
    state.clear = AsyncMock()
    message = SimpleNamespace(
        text="1234",
        from_user=SimpleNamespace(id=960004, username=None, first_name="A"),
        chat=SimpleNamespace(id=960004),
        answer=AsyncMock(),
    )

    await handlers_content.receive_length_custom(message, state)

    async with session_factory() as session:
        settings = await repos.get_channel_settings(session, channel_id)
    assert settings.post_length == "custom"
    assert settings.post_length_custom == 1234
    state.clear.assert_awaited_once()

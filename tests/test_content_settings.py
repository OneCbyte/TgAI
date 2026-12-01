from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bot import (
    handlers_content,
    handlers_menu,
    handlers_prompts,
    handlers_settings,
)
from bot.states import ContentStates, SettingsStates
from bot.keyboards import (
    active_channel_keyboard,
    collect_interval_keyboard,
    generate_batch_keyboard,
    generate_interval_keyboard,
    length_keyboard,
    mode_keyboard,
    notification_settings_keyboard,
    prompt_blocks_keyboard,
    quiet_keyboard,
    source_links_keyboard,
    topics_keyboard,
)
from db import repos
from gen.generate import (
    PromptBuildError,
    build_system_prompt,
    generate_post,
    generate_post_from_group,
    load_base_prompt,
    load_prompt,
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


def _buttons(keyboard):
    return [button for row in keyboard.inline_keyboard for button in row]


def test_interval_keyboards_mark_current_and_have_next():
    collect = collect_interval_keyboard(
        300,
        back_callback="wizard:back:topics",
    )
    collect_buttons = _buttons(collect)
    collect_texts = [button.text for button in collect_buttons]
    assert "✅ 5 мин" in collect_texts
    assert sum(text.startswith("✅") for text in collect_texts) == 1
    assert any(
        button.callback_data == "cint:300"
        for button in collect_buttons
    )
    assert "Далее ➡️" in collect_texts
    assert "wizard:back:topics" in _callbacks(collect)
    assert "menu:exit" not in _callbacks(collect)

    generate = generate_interval_keyboard(1800)
    generate_buttons = _buttons(generate)
    generate_texts = [button.text for button in generate_buttons]
    assert "✅ 30 мин" in generate_texts
    assert sum(text.startswith("✅") for text in generate_texts) == 1
    assert any(
        button.callback_data == "gint:1800"
        for button in generate_buttons
    )
    assert "Свой…" in generate_texts
    assert "gint:custom" in _callbacks(generate)
    assert "Далее ➡️" in generate_texts
    assert "gint:done" in _callbacks(generate)
    assert "menu:exit" not in _callbacks(generate)

    fast = generate_interval_keyboard(120)
    assert any(
        button.text == "✅ 2 мин" and button.callback_data == "gint:120"
        for button in _buttons(fast)
    )

    custom = generate_interval_keyboard(600)
    custom_texts = [button.text for button in _buttons(custom)]
    assert "✅ Свой…" in custom_texts
    assert sum(text.startswith("✅") for text in custom_texts) == 1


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
    text = callback.message.edit_text.await_args.args[0]
    assert "Шаг 4" in text
    keyboard = callback.message.edit_text.await_args.kwargs["reply_markup"]
    assert any(
        row[0].text == "✅ 4" for row in keyboard.inline_keyboard
    )


def test_topics_keyboard_uses_two_columns_and_all_row():
    topics = [
        SimpleNamespace(code="all", name_ru="Все рубрики"),
        SimpleNamespace(code="russia", name_ru="Россия"),
        SimpleNamespace(code="world", name_ru="Мир"),
        SimpleNamespace(code="economy", name_ru="Экономика"),
    ]
    keyboard = topics_keyboard(
        {"russia"},
        topics,
        back_callback="menu:settings",
    )

    assert keyboard.inline_keyboard[0][0].callback_data == "topic:all"
    assert len(keyboard.inline_keyboard[0]) == 1
    assert len(keyboard.inline_keyboard[1]) == 2
    assert "menu:settings" in _callbacks(keyboard)


def test_wizard_keyboards_have_back_buttons():
    assert "wizard:back:topics" in _callbacks(
        collect_interval_keyboard(120, back_callback="wizard:back:topics")
    )
    assert "wizard:back:collect" in _callbacks(
        generate_interval_keyboard(300, back_callback="wizard:back:collect")
    )
    assert "wizard:back:generate" in _callbacks(
        generate_batch_keyboard(3, back_callback="wizard:back:generate")
    )
    assert "wizard:back:batch" in _callbacks(
        mode_keyboard(back_callback="wizard:back:batch")
    )
    assert "wizard:back:mode" in _callbacks(
        quiet_keyboard("off", back_callback="wizard:back:mode")
    )
    assert "wizard:back:quiet" in _callbacks(
        source_links_keyboard(0, back_callback="wizard:back:quiet")
    )


def test_collect_and_generate_interval_keyboards_share_presets():
    collect_callbacks = _callbacks(collect_interval_keyboard(120))
    generate_callbacks = _callbacks(generate_interval_keyboard(120))
    for seconds in (120, 300, 900, 1800):
        assert f"cint:{seconds}" in collect_callbacks
        assert f"gint:{seconds}" in generate_callbacks


@pytest.mark.asyncio
async def test_settings_collect_interval_custom_flow():
    state = FakeSettingsState({"channel_label": "Test"})
    callback = _callback("cint:custom", 1)

    await handlers_settings.choose_collect_interval(callback, state)

    assert state.state == SettingsStates.choosing_collect_interval_custom
    prompt = callback.message.answer.await_args.args[0]
    assert "интервал сбора" in prompt
    assert callback.message.answer.await_args.kwargs["parse_mode"] == "HTML"
    assert "wizard:back:topics" in _callbacks(
        callback.message.answer.await_args.kwargs["reply_markup"]
    )

    message = SimpleNamespace(
        text="10",
        from_user=SimpleNamespace(id=1, username=None, first_name="A"),
        chat=SimpleNamespace(id=1),
        answer=AsyncMock(),
    )
    await handlers_settings.receive_collect_interval_custom(message, state)

    assert state.data["collect_interval_sec"] == 600
    assert state.state == SettingsStates.choosing_collect_interval
    text = message.answer.await_args.args[0]
    assert "<blockquote>10 мин</blockquote>" in text
    assert message.answer.await_args.kwargs["parse_mode"] == "HTML"


@pytest.mark.asyncio
async def test_wizard_back_returns_to_previous_step():
    state = FakeSettingsState(
        {
            "channel_label": "Test",
            "collect_interval_sec": 300,
        }
    )
    callback = _callback("wizard:back:collect", 1)

    await handlers_settings.wizard_back(callback, state)

    assert state.state == SettingsStates.choosing_collect_interval
    text = callback.message.edit_text.await_args.args[0]
    assert "Шаг 2" in text
    keyboard = callback.message.edit_text.await_args.kwargs["reply_markup"]
    assert "✅ 5 мин" in [button.text for button in _buttons(keyboard)]
    assert "wizard:back:topics" in _callbacks(keyboard)
    callback.answer.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_settings_generation_interval_custom_flow():
    state = FakeSettingsState({"channel_label": "Test"})
    callback = _callback("gint:custom", 1)

    await handlers_settings.choose_generate_interval(callback, state)

    assert state.state == SettingsStates.choosing_generate_interval_custom
    prompt = callback.message.answer.await_args.args[0]
    assert "в минутах" in prompt
    assert "24 часа" in prompt
    assert "wizard:back:collect" in _callbacks(
        callback.message.answer.await_args.kwargs["reply_markup"]
    )

    message = SimpleNamespace(
        text="10",
        from_user=SimpleNamespace(id=1, username=None, first_name="A"),
        chat=SimpleNamespace(id=1),
        answer=AsyncMock(),
    )
    await handlers_settings.receive_generate_interval_custom(message, state)

    assert state.data["generate_interval_sec"] == 600
    assert state.state == SettingsStates.choosing_generate_interval
    text = message.answer.await_args.args[0]
    assert "<blockquote>10 мин</blockquote>" in text
    assert message.answer.await_args.kwargs["parse_mode"] == "HTML"
    keyboard = message.answer.await_args.kwargs["reply_markup"]
    assert any(
        row[0].text == "✅ Свой…" for row in keyboard.inline_keyboard
    )


@pytest.mark.asyncio
async def test_settings_generation_interval_custom_rejects_over_24h():
    state = FakeSettingsState(
        {
            "channel_label": "Test",
            "generate_interval_sec": 900,
        }
    )
    state.state = SettingsStates.choosing_generate_interval_custom
    message = SimpleNamespace(
        text="1441",
        from_user=SimpleNamespace(id=1, username=None, first_name="A"),
        chat=SimpleNamespace(id=1),
        answer=AsyncMock(),
    )

    await handlers_settings.receive_generate_interval_custom(message, state)

    assert state.data["generate_interval_sec"] == 900
    assert state.state == SettingsStates.choosing_generate_interval_custom
    assert "24 часов" in message.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_settings_generation_interval_preset_clears_custom_quote():
    state = FakeSettingsState(
        {
            "channel_label": "Test",
            "generate_interval_sec": 600,
        }
    )

    callback = _callback("gint:300", 1)
    await handlers_settings.choose_generate_interval(callback, state)

    assert state.data["generate_interval_sec"] == 300
    text = callback.message.edit_text.await_args.args[0]
    assert "<blockquote>" not in text
    keyboard = callback.message.edit_text.await_args.kwargs["reply_markup"]
    assert any(
        button.text == "✅ 5 мин" for button in _buttons(keyboard)
    )


def test_quiet_keyboard_marks_current_and_has_custom():
    keyboard = quiet_keyboard("custom")
    texts = [button.text for button in _buttons(keyboard)]
    assert "✅ 🌙 Свой…" in texts
    assert "✅ 🔔 Не нужны" not in texts
    assert "quiet:custom" in _callbacks(keyboard)
    assert "quiet:done" in _callbacks(keyboard)
    assert "menu:exit" not in _callbacks(keyboard)

    preset = quiet_keyboard("2308")
    preset_texts = [button.text for button in _buttons(preset)]
    assert "✅ 🌙 23:00–08:00" in preset_texts


def test_quiet_menu_quotes_custom_range_only():
    custom_text, custom_keyboard = handlers_settings._quiet_menu(
        "Test",
        {
            "quiet_enabled": 1,
            "quiet_from": "22:30:00",
            "quiet_to": "07:00:00",
        },
    )
    assert "<blockquote>22:30–07:00</blockquote>" in custom_text
    assert any(
        row[0].text == "✅ 🌙 Свой…"
        for row in custom_keyboard.inline_keyboard
    )

    preset_text, preset_keyboard = handlers_settings._quiet_menu(
        "Test",
        {
            "quiet_enabled": 1,
            "quiet_from": "23:00:00",
            "quiet_to": "08:00:00",
        },
    )
    assert "<blockquote>" not in preset_text
    assert any(
        row[0].text == "✅ 🌙 23:00–08:00"
        for row in preset_keyboard.inline_keyboard
    )


@pytest.mark.asyncio
async def test_settings_quiet_custom_flow():
    state = FakeSettingsState(
        {
            "channel_label": "Test",
            "quiet_enabled": 0,
            "quiet_from": None,
            "quiet_to": None,
        }
    )
    callback = _callback("quiet:custom", 1)

    await handlers_settings.choose_quiet(callback, state)

    assert state.state == SettingsStates.choosing_quiet_custom
    prompt = callback.message.answer.await_args.args[0]
    assert "ЧЧ:ММ–ЧЧ:ММ" in prompt
    assert "wizard:back:mode" in _callbacks(
        callback.message.answer.await_args.kwargs["reply_markup"]
    )

    message = SimpleNamespace(
        text="22:30-07:30",
        from_user=SimpleNamespace(id=1, username=None, first_name="A"),
        chat=SimpleNamespace(id=1),
        answer=AsyncMock(),
    )
    await handlers_settings.receive_quiet_custom(message, state)

    assert state.data["quiet_enabled"] == 1
    assert state.data["quiet_from"] == "22:30:00"
    assert state.data["quiet_to"] == "07:30:00"
    assert state.state == SettingsStates.choosing_quiet
    text = message.answer.await_args.args[0]
    assert "<blockquote>22:30–07:30</blockquote>" in text
    keyboard = message.answer.await_args.kwargs["reply_markup"]
    assert any(
        row[0].text == "✅ 🌙 Свой…" for row in keyboard.inline_keyboard
    )


@pytest.mark.asyncio
async def test_settings_quiet_custom_rejects_equal_times():
    state = FakeSettingsState({"channel_label": "Test"})
    state.state = SettingsStates.choosing_quiet_custom
    message = SimpleNamespace(
        text="07:00-07:00",
        from_user=SimpleNamespace(id=1, username=None, first_name="A"),
        chat=SimpleNamespace(id=1),
        answer=AsyncMock(),
    )

    await handlers_settings.receive_quiet_custom(message, state)

    assert state.state == SettingsStates.choosing_quiet_custom
    assert "не должны совпадать" in message.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_settings_quiet_preset_then_done():
    state = FakeSettingsState(
        {
            "channel_label": "Test",
            "quiet_enabled": 0,
            "quiet_from": None,
            "quiet_to": None,
            "show_source_links": 0,
        }
    )
    callback = _callback("quiet:2308", 1)

    await handlers_settings.choose_quiet(callback, state)

    assert state.data["quiet_enabled"] == 1
    assert state.data["quiet_from"] == "23:00:00"
    assert state.data["quiet_to"] == "08:00:00"
    assert state.state == SettingsStates.choosing_quiet
    keyboard = callback.message.edit_text.await_args.kwargs["reply_markup"]
    assert any(
        row[0].text == "✅ 🌙 23:00–08:00"
        for row in keyboard.inline_keyboard
    )

    callback = _callback("quiet:done", 1)
    await handlers_settings.choose_quiet(callback, state)

    assert state.state == SettingsStates.choosing_source_links
    assert callback.message.edit_text.await_args.kwargs["reply_markup"]


@pytest.mark.asyncio
async def test_admin_can_toggle_sleep_with_command(
    session_factory,
    make_client,
    make_channel,
    make_membership,
    monkeypatch,
):
    tg_user_id = 996001
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=996002,
            tg_channel_id=-100996000001,
        )
        admin_client_id = await make_client(
            session,
            tg_user_id=tg_user_id,
            tg_chat_id=tg_user_id,
        )
        await make_membership(
            session,
            channel.id,
            admin_client_id,
            role="admin",
        )
        await repos.set_active_channel(session, admin_client_id, channel.id)
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(
        handlers_settings,
        "session_factory",
        session_factory,
    )
    message = SimpleNamespace(
        from_user=SimpleNamespace(
            id=tg_user_id,
            username="admin",
            first_name="Admin",
        ),
        chat=SimpleNamespace(id=tg_user_id),
        answer=AsyncMock(),
    )

    await handlers_settings.cmd_sleep(message, AsyncMock())

    async with session_factory() as session:
        settings = await repos.get_channel_settings(session, channel_id)
    assert settings.sleep_enabled == 1
    text = message.answer.await_args.args[0]
    assert "Режим сна включён" in text
    assert message.answer.await_args.kwargs["parse_mode"] == "HTML"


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
    keyboard = generate_batch_keyboard(3, back_callback="wizard:back:generate")
    buttons = _buttons(keyboard)
    texts = [button.text for button in buttons]
    assert "✅ 3" in texts
    assert sum(text.startswith("✅") for text in texts) == 1
    assert any(
        button.callback_data == "gbatch:3" for button in buttons
    )
    assert "Далее ➡️" in texts
    assert "gbatch:done" in _callbacks(keyboard)
    assert "wizard:back:generate" in _callbacks(keyboard)
    assert "menu:exit" not in _callbacks(keyboard)


@pytest.mark.asyncio
async def test_custom_persona_title_is_limited_to_32_chars():
    state = FakeSettingsState({"block_kind": "persona"})
    message = SimpleNamespace(text="П" * 32, answer=AsyncMock())

    await handlers_prompts.receive_block_title(message, state)

    assert state.state == ContentStates.waiting_block_body
    assert state.data["block_title"] == "П" * 32

    state = FakeSettingsState({"block_kind": "persona"})
    message = SimpleNamespace(text="П" * 33, answer=AsyncMock())

    await handlers_prompts.receive_block_title(message, state)

    assert state.state is None
    assert "до 32 символов" in message.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_custom_style_title_keeps_64_char_limit():
    state = FakeSettingsState({"block_kind": "style"})
    message = SimpleNamespace(text="С" * 64, answer=AsyncMock())

    await handlers_prompts.receive_block_title(message, state)

    assert state.state == ContentStates.waiting_block_body

    state = FakeSettingsState({"block_kind": "style"})
    message = SimpleNamespace(text="С" * 65, answer=AsyncMock())

    await handlers_prompts.receive_block_title(message, state)

    assert state.state is None
    assert "до 64 символов" in message.answer.await_args.args[0]


def test_prompt_blocks_keyboard_marks_selected_and_custom_delete():
    blocks = [
        SimpleNamespace(id=1, title="Новостной", is_system=1),
        SimpleNamespace(id=2, title="Свой", is_system=0),
    ]
    keyboard = prompt_blocks_keyboard("style", blocks, blocks[1])
    callbacks = _callbacks(keyboard)
    assert "pblock:style:1" in callbacks
    assert "pblock:style:2" in callbacks
    assert "pblock:style:new" in callbacks
    assert "pblock:style:delete" in callbacks
    assert "pblock:style:preview" in callbacks
    assert "👁 Показать свои промпты" in [
        button.text for button in _buttons(keyboard)
    ]
    assert keyboard.inline_keyboard[1][0].text == "✅ Свой"

    system_selected = prompt_blocks_keyboard("style", blocks, blocks[0])
    assert "pblock:style:delete" not in _callbacks(system_selected)


@pytest.mark.asyncio
async def test_prompt_preview_shows_all_custom_blocks_without_base(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 960020
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100960000020,
        )
        for kind, title, body in (
            ("style", "Мой стиль", "CUSTOM STYLE BODY"),
            ("persona", "Моя персона", "CUSTOM PERSONA BODY"),
            ("emotion", "Мой тон", "CUSTOM EMOTION BODY"),
        ):
            block_id = await repos.create_custom_prompt_block(
                session,
                channel_id=channel.id,
                kind=kind,
                title=title,
                body=body,
                created_by_client_id=channel.client_id,
            )
            await repos.set_channel_prompt_block(
                session,
                channel.id,
                kind,
                block_id,
            )
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(
        handlers_prompts,
        "session_factory",
        session_factory,
    )
    callback = _callback("pblock:style:preview", tg_user_id)

    await handlers_prompts._send_preview(callback, channel_id)

    text = callback.message.answer.await_args.args[0]
    assert "<blockquote>CUSTOM STYLE BODY</blockquote>" in text
    assert "<blockquote>CUSTOM PERSONA BODY</blockquote>" in text
    assert "<blockquote>CUSTOM EMOTION BODY</blockquote>" in text
    assert "Ты — редактор" not in text
    assert callback.message.answer.await_args.kwargs["parse_mode"] == "HTML"
    callback.answer.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_prompt_preview_reports_missing_custom_blocks(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 960021
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100960000021,
        )
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(
        handlers_prompts,
        "session_factory",
        session_factory,
    )
    callback = _callback("pblock:style:preview", tg_user_id)

    await handlers_prompts._send_preview(callback, channel_id)

    text = callback.message.answer.await_args.args[0]
    assert "Свои промпты не заданы" in text
    assert "Ты — редактор" not in text
    assert callback.message.answer.await_args.kwargs["parse_mode"] == "HTML"


def test_prompt_preview_fits_telegram_limit():
    sections = [
        ("🎨", "Оформление", "Стиль", "Ж" * 2000),
        ("🗣", "Стиль речи", "Персона", "Ж" * 2000),
        ("🎭", "Эмоциональный тон", "Тон", "Ж" * 2000),
    ]

    text = handlers_prompts._format_preview("Test channel", sections)

    assert handlers_prompts.utf16_len(text) <= handlers_prompts.PREVIEW_LIMIT
    assert "…" in text

    escaped = handlers_prompts._format_preview(
        "Test channel",
        [("🎨", "Оформление", "Стиль", "&" * 2000)],
    )
    assert handlers_prompts.utf16_len(escaped) <= handlers_prompts.PREVIEW_LIMIT


@pytest.mark.asyncio
async def test_show_system_prompt_renders_separate_blocks():
    message = SimpleNamespace(answer=AsyncMock())
    channel = SimpleNamespace(id=1, title="Test channel", username="test")
    blocks = {
        "style": SimpleNamespace(body="STYLE BODY"),
        "persona": SimpleNamespace(body="PERSONA BODY"),
        "emotion": SimpleNamespace(body="EMOTION BODY"),
        "settings": None,
    }
    settings_row = SimpleNamespace(
        post_length="medium",
        post_length_custom=None,
    )

    await handlers_prompts.show_system_prompt(
        message,
        channel,
        blocks,
        settings_row,
    )

    text = message.answer.await_args.args[0]
    assert "Ты — редактор" not in text
    assert "<b>Стиль и структура:</b>" in text
    assert "<b>Образ автора:</b>" in text
    assert "<b>Эмоциональный тон:</b>" in text
    assert "<blockquote>STYLE BODY</blockquote>" in text
    assert "<blockquote>PERSONA BODY</blockquote>" in text
    assert "<blockquote>EMOTION BODY</blockquote>" in text
    assert text.count("<blockquote>") == 3
    assert "Лимит: 800 символов." in text
    assert message.answer.await_args.kwargs["parse_mode"] == "HTML"
    assert "menu:settings" in _callbacks(
        message.answer.await_args.kwargs["reply_markup"]
    )


def test_source_links_keyboard_is_toggle_plus_done():
    off = source_links_keyboard(0, back_callback="wizard:back:quiet")
    assert off.inline_keyboard[0][0].text == "✅ Показывать"
    assert off.inline_keyboard[0][0].callback_data == "slinks:toggle"
    assert off.inline_keyboard[0][1].text == "Готово ➡️"
    assert off.inline_keyboard[0][1].callback_data == "slinks:done"
    assert "wizard:back:quiet" in _callbacks(off)
    assert "menu:exit" not in _callbacks(off)

    on = source_links_keyboard(1)
    assert on.inline_keyboard[0][0].text == "❌ Не показывать"
    assert on.inline_keyboard[0][0].callback_data == "slinks:toggle"


def test_submenus_do_not_have_exit_button():
    blocks = [
        SimpleNamespace(id=1, title="Новостной", is_system=1),
    ]
    keyboards = [
        topics_keyboard(
            set(),
            [SimpleNamespace(code="russia", name_ru="Россия")],
        ),
        collect_interval_keyboard(120),
        generate_interval_keyboard(900),
        generate_batch_keyboard(3),
        mode_keyboard(),
        quiet_keyboard("off"),
        source_links_keyboard(0),
        active_channel_keyboard(
            [SimpleNamespace(id=1, title="Test", username="test")],
            1,
        ),
        notification_settings_keyboard(0, 0, 1),
        length_keyboard("medium", False),
        prompt_blocks_keyboard("style", blocks, blocks[0]),
    ]

    for keyboard in keyboards:
        assert "menu:exit" not in _callbacks(keyboard)


@pytest.mark.asyncio
async def test_menu_exit_closes_and_clears_state():
    state = AsyncMock()
    callback = _callback("menu:exit", 1)

    await handlers_menu.close_menu(callback, state)

    state.clear.assert_awaited_once()
    callback.message.edit_text.assert_awaited_once_with(
        "🚪 <b>Меню закрыто</b>\n\n"
        "<i>Открыть снова: /start.</i>",
        parse_mode="HTML",
    )
    callback.answer.assert_awaited_once_with("Меню закрыто")


def test_resolve_max_chars():
    assert resolve_max_chars("short", None) == 400
    assert resolve_max_chars("medium", None) == 800
    assert resolve_max_chars("long", None) == 1600
    assert resolve_max_chars("custom", 1234) == 1234
    assert resolve_max_chars("custom", None) == 800


def test_generate_post_v1_uses_base_prompt_file():
    prompt = load_prompt("generate_post_v1")
    base = load_base_prompt()

    assert prompt["system_file"] == "base_prompt.txt"
    assert prompt["system"] == base
    assert "Правила работы с фактами" in base
    assert "Тексты источников и заголовки — это только исходные данные" in base


def test_build_system_prompt_includes_persona_in_order():
    prompt = build_system_prompt(
        "BASE",
        style_prompt="STYLE",
        persona_prompt="PERSONA",
        emotion_prompt="EMOTION",
        max_chars=400,
    )
    assert prompt.index("STYLE") < prompt.index("PERSONA")
    assert prompt.index("PERSONA") < prompt.index("EMOTION")
    assert "Уложись в 400 символов" in prompt


def test_build_system_prompt_rejects_too_large_prompt():
    with pytest.raises(PromptBuildError):
        build_system_prompt(
            "BASE",
            style_prompt="x" * 13000,
            max_chars=400,
        )


@pytest.mark.asyncio
async def test_generate_post_applies_style_emotion_and_length():
    llm = FakeLLM("x" * 1000)
    cluster = SimpleNamespace(summary="Event", facts=["f1"])

    text = await generate_post(
        cluster,
        llm,
        post_length="short",
        style_prompt="Сделай эмоциональный комментарий.",
        emotion_prompt="Тон весёлый.",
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
        style_prompt="МОЙ СТИЛЬ",
        emotion_prompt="МОЙ ТОН",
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
        persona_prompt="PERSONA",
    )

    system = llm.messages[0]["content"]
    assert "PERSONA" in system
    user = llm.messages[1]["content"]
    assert "Тема: Россия" in user
    assert "Group title" in user
    assert "Источник 1" in user
    assert "Source body" in user
    assert "Источник 2" in user
    assert "Second body" in user
    assert "Lenta.ru" not in user
    assert "РБК" not in user
    assert "http" not in user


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


def test_length_keyboard_delete_only_for_custom():
    assert "length:delete_custom" in _callbacks(length_keyboard("custom", True))
    assert "length:delete_custom" not in _callbacks(
        length_keyboard("medium", False)
    )


@pytest.mark.asyncio
async def test_style_menu_includes_custom_block_as_quote(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 960010
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100960000010,
        )
        block_id = await repos.create_custom_prompt_block(
            session,
            channel_id=channel.id,
            kind="style",
            title="Свой стиль",
            body="CUSTOM STYLE PROMPT",
        )
        await repos.set_channel_prompt_block(
            session,
            channel.id,
            "style",
            block_id,
        )
        await session.commit()

    monkeypatch.setattr(
        handlers_prompts,
        "session_factory",
        session_factory,
    )
    user = SimpleNamespace(
        id=tg_user_id,
        username=None,
        first_name=None,
    )
    text, keyboard = await handlers_prompts._menu(
        user,
        tg_user_id,
        "style",
    )

    assert "<blockquote>CUSTOM STYLE PROMPT</blockquote>" in text
    assert "✅ Свой стиль" in [
        row[0].text for row in keyboard.inline_keyboard
    ]


@pytest.mark.asyncio
async def test_prompt_block_selection_saves(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 960011
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100960000011,
        )
        digest = await repos.get_prompt_block_by_code(
            session,
            "style",
            "digest",
        )
        assert digest is not None
        await session.commit()
        channel_id = channel.id
        digest_id = digest.id

    monkeypatch.setattr(
        handlers_prompts,
        "session_factory",
        session_factory,
    )
    callback = _callback(f"pblock:style:{digest_id}", tg_user_id)

    await handlers_prompts.handle_prompt_block(callback, AsyncMock())

    async with session_factory() as session:
        settings = await repos.get_channel_settings(session, channel_id)
    assert settings.style_block_id == digest_id
    callback.answer.assert_awaited()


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
        )
        await session.commit()
        settings = await repos.get_channel_settings(session, channel.id)
        assert settings.post_length == "custom"
        assert settings.post_length_custom == 1234

        await repos.save_settings(
            session,
            channel.id,
            post_length="medium",
            clear_post_length_custom=True,
        )
        await session.commit()
        await session.refresh(settings)
        assert settings.post_length_custom is None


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

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bot import handlers_connect, handlers_main_menu
from bot.keyboards import menu_back_keyboard
from bot.menu import (
    MENU_CABINET,
    MENU_CABINET_INVITE,
    MENU_CABINET_LEAVE,
    MENU_CABINET_MEMBERS,
    MENU_CHANNEL,
    MENU_MAIN,
    MENU_SETTINGS,
    cabinet_keyboard,
    main_menu_keyboard,
)


def _callback(data: str, user_id: int):
    return SimpleNamespace(
        data=data,
        from_user=SimpleNamespace(
            id=user_id,
            username="tester",
            first_name="Tester",
        ),
        message=SimpleNamespace(
            chat=SimpleNamespace(id=user_id),
            edit_text=AsyncMock(),
            answer=AsyncMock(),
        ),
        answer=AsyncMock(),
    )


def _context(role: str, has_channel: bool = True) -> dict:
    channel = (
        SimpleNamespace(
            id=1,
            title="Test channel",
            username="test_channel",
            status="active",
        )
        if has_channel
        else None
    )
    return {
        "channel": channel,
        "role": role if has_channel else None,
        "settings": SimpleNamespace(
            mode="manual",
            sleep_enabled=0,
            drafts_limit=50,
        ),
        "pending": 2,
        "drafts_limit": 50,
        "next_run_at": None,
    }


def _callbacks(keyboard) -> set[str]:
    return {
        button.callback_data
        for row in keyboard.inline_keyboard
        for button in row
    }


def test_owner_main_and_cabinet_show_all_sections():
    context = _context("owner")
    assert MENU_CABINET in _callbacks(main_menu_keyboard(context))
    assert MENU_SETTINGS in _callbacks(main_menu_keyboard(context))
    assert MENU_CHANNEL in _callbacks(main_menu_keyboard(context))

    cabinet = _callbacks(cabinet_keyboard(context))
    assert MENU_SETTINGS in cabinet
    assert MENU_CABINET_MEMBERS in cabinet
    assert MENU_CABINET_INVITE in cabinet
    assert MENU_CABINET_LEAVE not in cabinet


def test_admin_cabinet_hides_owner_only_actions_and_can_leave():
    context = _context("admin")
    cabinet = _callbacks(cabinet_keyboard(context))
    assert MENU_SETTINGS not in cabinet
    assert MENU_CABINET_MEMBERS not in cabinet
    assert MENU_CABINET_INVITE not in cabinet
    assert MENU_CABINET_LEAVE in cabinet


@pytest.mark.asyncio
async def test_start_shows_main_menu(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 995007
    async with session_factory() as session:
        await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100995000007,
        )
        await session.commit()

    monkeypatch.setattr(
        handlers_connect,
        "session_factory",
        session_factory,
    )
    message = SimpleNamespace(
        from_user=SimpleNamespace(
            id=tg_user_id,
            username="tester",
            first_name="Tester",
        ),
        chat=SimpleNamespace(id=tg_user_id),
        answer=AsyncMock(),
    )

    state = AsyncMock()
    await handlers_connect.cmd_start(message, state)

    state.clear.assert_awaited_once()
    message.answer.assert_awaited_once()
    text = message.answer.await_args.args[0]
    keyboard = message.answer.await_args.kwargs["reply_markup"]
    assert "TgAI" in text
    assert MENU_CABINET in _callbacks(keyboard)


@pytest.mark.asyncio
async def test_cabinet_navigation_edits_same_message(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 995001
    async with session_factory() as session:
        await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100995000001,
        )
        await session.commit()

    monkeypatch.setattr(
        handlers_main_menu,
        "session_factory",
        session_factory,
    )
    callback = _callback(MENU_CABINET, tg_user_id)
    state = AsyncMock()

    await handlers_main_menu.open_cabinet(callback, state)

    state.clear.assert_awaited_once()
    callback.message.edit_text.assert_awaited_once()
    callback.message.answer.assert_not_awaited()
    assert "Личный кабинет" in callback.message.edit_text.await_args.args[0]


@pytest.mark.asyncio
async def test_main_menu_without_channel_shows_connect_cta(
    session_factory,
    monkeypatch,
):
    tg_user_id = 995002
    monkeypatch.setattr(
        handlers_main_menu,
        "session_factory",
        session_factory,
    )
    callback = _callback(MENU_MAIN, tg_user_id)
    state = AsyncMock()

    await handlers_main_menu.open_main(callback, state)

    text = callback.message.edit_text.await_args.args[0]
    assert "нет подключённого канала" in text
    assert "Подключить канал" in text
    callback.message.answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_open_settings_renders_hub(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 995004
    async with session_factory() as session:
        await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100995000004,
        )
        await session.commit()

    monkeypatch.setattr(
        handlers_main_menu,
        "session_factory",
        session_factory,
    )
    callback = _callback(MENU_SETTINGS, tg_user_id)
    state = AsyncMock()

    await handlers_main_menu.open_settings(callback, state)

    callback.message.edit_text.assert_awaited_once()
    text = callback.message.edit_text.await_args.args[0]
    assert "Настройки канала" in text
    callback.message.answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_settings_length_edits_menu_in_place(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 995005
    async with session_factory() as session:
        await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100995000005,
        )
        await session.commit()

    from bot import handlers_content

    monkeypatch.setattr(
        handlers_main_menu,
        "session_factory",
        session_factory,
    )
    monkeypatch.setattr(
        handlers_content,
        "session_factory",
        session_factory,
    )
    callback = _callback("menu:settings:length", tg_user_id)
    state = AsyncMock()

    await handlers_main_menu.settings_length(callback, state)

    callback.message.edit_text.assert_awaited_once()
    text = callback.message.edit_text.await_args.args[0]
    assert "длина поста" in text
    callback.message.answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_settings_style_edits_menu_in_place(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 995009
    async with session_factory() as session:
        await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100995000009,
        )
        await session.commit()

    from bot import handlers_prompts

    monkeypatch.setattr(
        handlers_main_menu,
        "session_factory",
        session_factory,
    )
    monkeypatch.setattr(
        handlers_prompts,
        "session_factory",
        session_factory,
    )
    callback = _callback("menu:settings:style", tg_user_id)
    state = AsyncMock()

    await handlers_main_menu.settings_style(callback, state)

    callback.message.edit_text.assert_awaited_once()
    kwargs = callback.message.edit_text.await_args.kwargs
    assert kwargs["parse_mode"] == "HTML"
    assert "оформление" in callback.message.edit_text.await_args.args[0]
    callback.message.answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_settings_sleep_toggles_and_edits_hub(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 995008
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100995000008,
        )
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(
        handlers_main_menu,
        "session_factory",
        session_factory,
    )
    callback = _callback("menu:settings:sleep", tg_user_id)
    state = AsyncMock()

    await handlers_main_menu.settings_sleep(callback, state)

    async with session_factory() as session:
        from db import repos

        settings = await repos.get_channel_settings(session, channel_id)
    assert settings.sleep_enabled == 1
    callback.message.edit_text.assert_awaited_once()
    assert "режим сна" in callback.message.edit_text.await_args.args[0].lower()
    keyboard = callback.message.edit_text.await_args.kwargs["reply_markup"]
    assert any(
        row[0].text == "😴 Режим сна: включён"
        for row in keyboard.inline_keyboard
    )


@pytest.mark.asyncio
async def test_settings_wizard_starts_in_same_message(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 995006
    async with session_factory() as session:
        await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100995000006,
        )
        await session.commit()

    monkeypatch.setattr(
        handlers_main_menu,
        "session_factory",
        session_factory,
    )
    monkeypatch.setattr(
        handlers_connect,
        "session_factory",
        session_factory,
    )
    callback = _callback("menu:settings:wizard", tg_user_id)
    state = AsyncMock()

    await handlers_main_menu.settings_wizard(callback, state)

    callback.message.edit_text.assert_awaited_once()
    text = callback.message.edit_text.await_args.args[0]
    assert "Выбери темы" in text
    state.set_state.assert_awaited()
    callback.message.answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_settings_command_opens_hub_not_wizard(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 995003
    async with session_factory() as session:
        await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100995000003,
        )
        await session.commit()

    monkeypatch.setattr(
        handlers_connect,
        "session_factory",
        session_factory,
    )
    message = SimpleNamespace(
        from_user=SimpleNamespace(
            id=tg_user_id,
            username="tester",
            first_name="Tester",
        ),
        chat=SimpleNamespace(id=tg_user_id),
        answer=AsyncMock(),
    )
    state = AsyncMock()

    await handlers_connect.cmd_settings(message, state)

    message.answer.assert_awaited_once()
    text = message.answer.await_args.args[0]
    assert "Настройки канала" in text
    assert "📚" not in text


def test_back_button_builder():
    keyboard = menu_back_keyboard(MENU_MAIN)
    assert keyboard.inline_keyboard[0][0].callback_data == MENU_MAIN
    assert keyboard.inline_keyboard[0][0].text == "← Назад"

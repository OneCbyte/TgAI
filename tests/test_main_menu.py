from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bot import handlers_connect, handlers_main_menu
from bot.keyboards import menu_back_keyboard
from bot.menu import (
    MENU_CABINET,
    MENU_CABINET_INVITE,
    MENU_CABINET_MEMBERS,
    MENU_CHANNEL,
    MENU_CHANNEL_SLEEP,
    MENU_CHANNEL_STATUS,
    MENU_CHANNEL_UNLINK,
    MENU_CLEAR_QUEUE,
    MENU_GENERATE_NOW,
    MENU_MAIN,
    MENU_SETTINGS,
    MENU_SETTINGS_LINKS,
    MENU_SETTINGS_PAGE_1,
    MENU_SETTINGS_PAGE_2,
    MENU_SETTINGS_PROMPT,
    MENU_SETTINGS_PUBLICATION,
    MENU_SETTINGS_SCHEDULE,
    MENU_SETTINGS_TOPICS,
    cabinet_keyboard,
    channel_keyboard,
    format_local_dt,
    load_menu_context,
    main_menu_keyboard,
    main_menu_text,
    settings_keyboard,
    settings_text,
    status_keyboard,
)
from db import models as m
from db import repos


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
            generate_interval_sec=900,
            generate_batch_size=3,
            quiet_enabled=1,
            quiet_from=datetime(2026, 12, 1, 23, 0).time(),
            quiet_to=datetime(2026, 12, 1, 8, 0).time(),
            show_source_links=0,
            post_length="medium",
        ),
        "prompt_selection": {
            "style": SimpleNamespace(title="Новостной"),
            "persona": SimpleNamespace(title="Корреспондент"),
            "emotion": SimpleNamespace(title="Нейтральный"),
        },
        "topics": [
            SimpleNamespace(code="russia", name_ru="Россия"),
            SimpleNamespace(code="world", name_ru="Мир"),
        ],
        "pending": 2,
        "drafts_limit": 50,
        "waiting": 3,
        "next_run_at": None,
        "timezone": "Europe/Moscow",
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
    assert MENU_CHANNEL_UNLINK not in cabinet


def test_admin_cabinet_hides_owner_only_actions_and_can_leave():
    context = _context("admin")
    cabinet = _callbacks(cabinet_keyboard(context))
    assert MENU_SETTINGS not in cabinet
    assert MENU_CABINET_MEMBERS not in cabinet
    assert MENU_CABINET_INVITE not in cabinet
    assert MENU_CHANNEL_UNLINK not in cabinet

    channel = channel_keyboard(context)
    assert MENU_CHANNEL_UNLINK in _callbacks(channel)
    assert "🚪 Покинуть канал" in [
        button.text
        for row in channel.inline_keyboard
        for button in row
    ]


def test_channel_sleep_is_available_for_owner_and_admin():
    for role in ("owner", "admin"):
        context = _context(role)
        assert MENU_CHANNEL_SLEEP in _callbacks(channel_keyboard(context))


def test_settings_page_1_uses_two_columns():
    keyboard = settings_keyboard(_context("owner"))

    assert [button.text for button in keyboard.inline_keyboard[0]] == [
        "📚 Рубрики",
        "🕒 Расписание",
    ]
    assert [button.text for button in keyboard.inline_keyboard[1]] == [
        "🔗 Ссылки",
        "😴 Сон: выкл",
    ]
    assert keyboard.inline_keyboard[2][0].text == "📣 Режим публикации"
    assert keyboard.inline_keyboard[2][0].callback_data == (
        MENU_SETTINGS_PUBLICATION
    )
    callbacks = _callbacks(keyboard)
    assert {
        MENU_SETTINGS_TOPICS,
        MENU_SETTINGS_SCHEDULE,
        MENU_SETTINGS_LINKS,
        MENU_SETTINGS_PUBLICATION,
        MENU_SETTINGS_PAGE_2,
    } <= callbacks
    nav = keyboard.inline_keyboard[-1]
    assert [button.callback_data for button in nav] == [
        "menu:cabinet",
        MENU_SETTINGS_PAGE_2,
    ]
    assert all(len(row) <= 2 for row in keyboard.inline_keyboard)


def test_settings_page_2_uses_two_columns():
    keyboard = settings_keyboard(_context("owner"), page=2)

    assert [button.text for button in keyboard.inline_keyboard[0]] == [
        "📏 Длина",
        "🎨 Структура",
    ]
    assert [button.text for button in keyboard.inline_keyboard[1]] == [
        "🗣 Персона",
        "🎭 Эмоции",
    ]
    assert keyboard.inline_keyboard[2][0].text == "🧩 Системный промпт"
    assert keyboard.inline_keyboard[2][0].callback_data == MENU_SETTINGS_PROMPT
    assert [button.callback_data for button in keyboard.inline_keyboard[-1]] == [
        MENU_SETTINGS_PAGE_1,
        "menu:cabinet",
    ]
    assert all(len(row) <= 2 for row in keyboard.inline_keyboard)


def test_settings_text_has_two_pages():
    context = _context("owner")

    page_1 = settings_text(context, 1)
    assert "Страница 1 из 2" in page_1
    assert "Рубрики" in page_1
    assert "Россия, Мир" in page_1
    assert "Сбор по рубрике" not in page_1
    assert "Режим публикации" not in page_1
    assert "Структура" not in page_1

    page_2 = settings_text(context, 2)
    assert "Страница 2 из 2" in page_2
    assert "Длина" in page_2
    assert "Структура" in page_2
    assert "Персона" in page_2
    assert "Эмоции" in page_2
    assert "Рубрики" not in page_2


def test_exit_only_in_main_menu():
    context = _context("owner")
    assert "menu:exit" in _callbacks(main_menu_keyboard(context))
    for keyboard in (
        cabinet_keyboard(context),
        settings_keyboard(context),
        settings_keyboard(context, page=2),
        channel_keyboard(context),
        status_keyboard(),
    ):
        assert "menu:exit" not in _callbacks(keyboard)


def test_format_local_dt_uses_client_timezone():
    value = datetime(2026, 11, 30, 22, 40)
    assert (
        format_local_dt(value, "Europe/Moscow")
        == "01.12 в 01:40 (МСК)"
    )
    assert (
        format_local_dt(None, "Europe/Moscow", empty="не запланирована")
        == "не запланирована"
    )


def test_main_menu_next_generation_is_shown_locally():
    context = _context("owner")
    context["next_run_at"] = datetime(2026, 11, 30, 22, 40)
    user = SimpleNamespace(id=1, username="tester", first_name="Tester")

    text = main_menu_text(context, user)

    assert "01.12 в 01:40 (МСК)" in text
    assert "Очередь на генерацию" in text
    assert "3" in text
    assert "UTC" not in text


def test_main_menu_has_priority_generation_button():
    context = _context("owner")

    main = _callbacks(main_menu_keyboard(context))
    assert MENU_GENERATE_NOW in main
    assert MENU_CLEAR_QUEUE in main
    assert MENU_MAIN not in main

    assert MENU_CHANNEL in _callbacks(channel_keyboard(context))


def test_main_menu_buttons_use_two_columns():
    for role in ("owner", "admin"):
        keyboard = main_menu_keyboard(_context(role))
        assert all(
            len(row) <= 2
            for row in keyboard.inline_keyboard
        )

    keyboard = main_menu_keyboard(_context("owner", has_channel=False))
    assert all(
        len(row) <= 2
        for row in keyboard.inline_keyboard
    )
    assert MENU_CLEAR_QUEUE not in _callbacks(keyboard)
    status = _callbacks(status_keyboard())
    assert MENU_CHANNEL_STATUS in status
    assert MENU_CHANNEL in status


@pytest.mark.asyncio
async def test_load_menu_context_uses_channel_timezone(
    session_factory,
    make_channel,
):
    tg_user_id = 995008
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100995000008,
        )
        client = await session.get(m.Client, channel.created_by_client_id)
        assert client is not None
        client.timezone = "Asia/Tokyo"
        channel.timezone = "Europe/Berlin"
        await repos.set_channel_topics(session, channel.id, ["russia"])
        await session.commit()

    user = SimpleNamespace(
        id=tg_user_id,
        username="tester",
        first_name="Tester",
    )
    async with session_factory() as session:
        context = await load_menu_context(session, user, tg_user_id)
        await session.commit()

    assert context["timezone"] == "Europe/Berlin"


@pytest.mark.asyncio
async def test_status_uses_channel_timezone_and_shows_metrics(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 995009
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100995000009,
        )
        client = await session.get(m.Client, channel.created_by_client_id)
        assert client is not None
        client.timezone = "Asia/Tokyo"
        channel.timezone = "Europe/Berlin"
        await repos.set_channel_topics(session, channel.id, ["russia"])
        await repos.set_job_status(
            session,
            channel.id,
            status="scheduled",
            next_run_at=datetime(2026, 12, 10, 10, 0),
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

    await handlers_connect.cmd_status(message)

    text = message.answer.await_args.args[0]
    assert "10.12 в 11:00 (UTC+01:00)" in text
    assert "Метрики за 7 дней" in text
    assert "Ожидает генерации" in text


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
    sync_identity = AsyncMock()
    monkeypatch.setattr(
        handlers_connect.channel_sync,
        "sync_active_channel_identity",
        sync_identity,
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
    bot = SimpleNamespace()
    await handlers_connect.cmd_start(message, state, bot=bot)

    sync_identity.assert_awaited_once_with(
        bot,
        message.from_user,
        tg_user_id,
    )
    state.clear.assert_awaited_once()
    message.answer.assert_awaited_once()
    text = message.answer.await_args.args[0]
    keyboard = message.answer.await_args.kwargs["reply_markup"]
    assert "NewsShifter" in text
    assert "Главное меню NewsShifter" in text
    assert "<blockquote>" in text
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
async def test_generate_now_enqueues_priority_job(monkeypatch):
    context = _context("owner")
    monkeypatch.setattr(
        handlers_main_menu.menu_ui,
        "load_menu_context",
        AsyncMock(return_value=context),
    )
    arq = SimpleNamespace(enqueue_job=AsyncMock(return_value=None))
    async def fake_get_arq():
        return arq

    monkeypatch.setattr(handlers_main_menu, "get_arq", fake_get_arq)
    callback = _callback(MENU_GENERATE_NOW, 1)
    state = AsyncMock()

    await handlers_main_menu.generate_now(callback, state)

    arq.enqueue_job.assert_awaited_once_with("generate_now", 1, 1)
    callback.answer.assert_any_await("⚡ Генерация запущена")


@pytest.mark.asyncio
async def test_generate_now_rejects_empty_queue(monkeypatch):
    context = _context("owner")
    context["waiting"] = 0
    monkeypatch.setattr(
        handlers_main_menu.menu_ui,
        "load_menu_context",
        AsyncMock(return_value=context),
    )
    arq = SimpleNamespace(enqueue_job=AsyncMock(return_value=None))
    async def fake_get_arq():
        return arq

    monkeypatch.setattr(handlers_main_menu, "get_arq", fake_get_arq)
    callback = _callback(MENU_GENERATE_NOW, 1)
    state = AsyncMock()

    await handlers_main_menu.generate_now(callback, state)

    arq.enqueue_job.assert_not_awaited()
    callback.answer.assert_awaited_once_with(
        "Нет свежих новостей для генерации",
        show_alert=True,
    )


@pytest.mark.asyncio
async def test_clear_queue_button_clears_channel_queue(monkeypatch):
    context = _context("owner")
    monkeypatch.setattr(
        handlers_main_menu.menu_ui,
        "load_menu_context",
        AsyncMock(return_value=context),
    )
    clear = AsyncMock(
        return_value=(True, 3, "🧹 Очередь очищена: 3 группы.")
    )
    monkeypatch.setattr(
        handlers_main_menu.handlers_queue,
        "clear_queue_for_channel",
        clear,
    )
    callback = _callback(MENU_CLEAR_QUEUE, 1)
    state = AsyncMock()

    await handlers_main_menu.clear_queue(callback, state)

    clear.assert_awaited_once_with(1, "Test channel")
    callback.answer.assert_awaited_once_with(
        "🧹 Очередь очищена: 3 группы.",
        show_alert=False,
    )
    state.clear.assert_awaited_once()
    callback.message.edit_text.assert_awaited_once()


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
async def test_settings_page_2_navigation_edits_message(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 995013
    async with session_factory() as session:
        await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100995000013,
        )
        await session.commit()

    monkeypatch.setattr(
        handlers_main_menu,
        "session_factory",
        session_factory,
    )
    callback = _callback(MENU_SETTINGS_PAGE_2, tg_user_id)
    state = AsyncMock()

    await handlers_main_menu.open_settings_page_2(callback, state)

    callback.message.edit_text.assert_awaited_once()
    text = callback.message.edit_text.await_args.args[0]
    assert "Страница 2 из 2" in text
    keyboard = callback.message.edit_text.await_args.kwargs["reply_markup"]
    assert MENU_SETTINGS_PAGE_1 in _callbacks(keyboard)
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
    assert "длина поста" in text.lower()
    assert "1024" in text
    assert "4000" in text
    callback.message.answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_settings_structure_edits_menu_in_place(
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

    await handlers_main_menu.settings_structure(callback, state)

    callback.message.edit_text.assert_awaited_once()
    kwargs = callback.message.edit_text.await_args.kwargs
    assert kwargs["parse_mode"] == "HTML"
    assert "структура" in callback.message.edit_text.await_args.args[0].lower()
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
    assert "сон" in callback.message.edit_text.await_args.args[0].lower()
    keyboard = callback.message.edit_text.await_args.kwargs["reply_markup"]
    assert any(
        button.text == "😴 Сон: вкл"
        for row in keyboard.inline_keyboard
        for button in row
    )


@pytest.mark.asyncio
async def test_channel_sleep_toggles_for_admin(
    session_factory,
    make_client,
    make_channel,
    make_membership,
    monkeypatch,
):
    tg_user_id = 995010
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=995011,
            tg_channel_id=-100995000010,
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
        handlers_main_menu,
        "session_factory",
        session_factory,
    )
    callback = _callback("menu:channel:sleep", tg_user_id)
    state = AsyncMock()

    await handlers_main_menu.channel_sleep(callback, state)

    async with session_factory() as session:
        settings = await repos.get_channel_settings(session, channel_id)
    assert settings.sleep_enabled == 1
    callback.answer.assert_awaited_once_with("Режим сна включён")
    text = callback.message.edit_text.await_args.args[0]
    assert "Режим сна" in text


@pytest.mark.asyncio
async def test_settings_prompt_opens_full_prompt(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 995012
    async with session_factory() as session:
        await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100995000012,
        )
        await session.commit()

    from bot import handlers_prompts

    monkeypatch.setattr(
        handlers_main_menu,
        "session_factory",
        session_factory,
    )
    show_prompt = AsyncMock()
    monkeypatch.setattr(
        handlers_prompts,
        "show_system_prompt",
        show_prompt,
    )
    callback = _callback(MENU_SETTINGS_PROMPT, tg_user_id)
    state = AsyncMock()

    await handlers_main_menu.settings_prompt(callback, state)

    show_prompt.assert_awaited_once()
    callback.answer.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_settings_topics_starts_in_same_message(
    session_factory,
    make_channel,
    monkeypatch,
):
    from bot import handlers_settings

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
        handlers_settings,
        "session_factory",
        session_factory,
    )
    callback = _callback(MENU_SETTINGS_TOPICS, tg_user_id)
    state = AsyncMock()

    await handlers_main_menu.settings_topics(callback, state)

    callback.message.edit_text.assert_awaited_once()
    text = callback.message.edit_text.await_args.args[0]
    assert "Выбери темы" in text
    state.set_state.assert_awaited()
    callback.message.answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_topics_done_saves_only_topics_and_opens_page_1(
    session_factory,
    make_channel,
    monkeypatch,
):
    from bot import handlers_settings

    tg_user_id = 995014
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100995000014,
        )
        await repos.save_settings(
            session,
            channel.id,
            generate_batch_size=4,
            mode="auto",
            show_source_links=1,
        )
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(
        handlers_settings,
        "session_factory",
        session_factory,
    )
    state = AsyncMock()
    state.get_data = AsyncMock(
        return_value={
            "channel_id": channel_id,
            "channel_label": "Test channel",
            "topics": ["russia", "world"],
        }
    )
    callback = _callback("topics:done", tg_user_id)

    await handlers_settings.finish_topic_selection(callback, state)

    async with session_factory() as session:
        codes = await repos.get_channel_topic_codes(session, channel_id)
        settings = await repos.get_channel_settings(session, channel_id)
    assert codes == ["russia", "world"]
    assert settings.generate_batch_size == 4
    assert settings.mode == "auto"
    assert settings.show_source_links == 1
    state.clear.assert_awaited()
    text = callback.message.edit_text.await_args.args[0]
    assert "Страница 1 из 2" in text
    assert "Россия, Мир" in text
    callback.answer.assert_awaited_once_with("Рубрики сохранены")


@pytest.mark.asyncio
async def test_all_topic_cannot_be_combined_with_concrete_topics(
    session_factory,
    make_channel,
    monkeypatch,
):
    from bot import handlers_settings

    tg_user_id = 995015
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100995000015,
        )
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(
        handlers_settings,
        "session_factory",
        session_factory,
    )
    state = AsyncMock()
    state.get_data = AsyncMock(
        return_value={
            "channel_id": channel_id,
            "channel_label": "Test channel",
            "topics": ["all", "russia"],
        }
    )
    callback = _callback("topics:done", tg_user_id)

    await handlers_settings.finish_topic_selection(callback, state)

    callback.answer.assert_awaited_once()
    assert "нельзя сочетать" in callback.answer.await_args.args[0]
    callback.message.edit_text.assert_not_awaited()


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

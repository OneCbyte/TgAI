import html
import re
from datetime import time

from aiogram import F, Router, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext

from bot import menu as menu_ui
from bot.deps import session_factory
from bot.keyboards import (
    INTERVAL_PRESET_SECONDS,
    WIZARD_BACK_BATCH,
    WIZARD_BACK_COLLECT,
    WIZARD_BACK_GENERATE,
    WIZARD_BACK_MODE,
    WIZARD_BACK_QUIET,
    WIZARD_BACK_TOPICS,
    collect_interval_keyboard,
    generate_batch_keyboard,
    generate_interval_keyboard,
    menu_back_keyboard,
    mode_keyboard,
    quiet_keyboard,
    source_links_keyboard,
    topics_keyboard,
)
from bot.states import SettingsStates
from db import repos
from db.session import utcnow


router = Router()

INTERVAL_MIN_SECONDS = 120
INTERVAL_MAX_SECONDS = 24 * 60 * 60
INTERVAL_MIN_MINUTES = INTERVAL_MIN_SECONDS // 60
INTERVAL_MAX_MINUTES = INTERVAL_MAX_SECONDS // 60

QUIET_PRESETS = {
    "2308": (time(23, 0), time(8, 0)),
    "0007": (time(0, 0), time(7, 0)),
}
QUIET_TIME_RE = re.compile(
    r"^\s*(\d{1,2}):(\d{2})\s*[-–—]\s*(\d{1,2}):(\d{2})\s*$"
)


def _source_links_label(show_source_links: int | bool | None) -> str:
    return "✅ Показывать" if show_source_links else "❌ Не показывать"


def _format_interval(seconds: int) -> str:
    if seconds % 3600 == 0:
        return f"{seconds // 3600} ч"
    if seconds < 3600:
        if seconds % 60 == 0:
            return f"{seconds // 60} мин"
        return f"{seconds} сек"
    hours, remainder = divmod(seconds, 3600)
    minutes = remainder // 60
    return f"{hours} ч {minutes} мин"


def _topics_menu(
    channel_label: str,
    selected: set[str],
    topics: list,
):
    text = menu_ui.wizard_text(
        channel_label,
        "<b>Шаг 1.</b> Выбери темы (можно несколько):",
    )
    return text, topics_keyboard(
        selected,
        topics,
        back_callback="menu:settings",
    )


def _collect_interval_menu(
    channel_label: str,
    seconds: int,
    back_callback: str = WIZARD_BACK_TOPICS,
):
    text = menu_ui.wizard_text(
        channel_label,
        "<b>Шаг 2.</b> Как часто собирать новости?",
    )
    if seconds not in INTERVAL_PRESET_SECONDS:
        text += (
            "\n\n<i>Свой интервал сбора:</i>\n"
            f"<blockquote>{_format_interval(seconds)}</blockquote>"
        )
    return text, collect_interval_keyboard(
        seconds,
        back_callback=back_callback,
    )


def _generate_interval_menu(
    channel_label: str,
    seconds: int,
    back_callback: str = WIZARD_BACK_COLLECT,
):
    text = menu_ui.wizard_text(
        channel_label,
        "<b>Шаг 3.</b> Как часто генерировать посты?",
    )
    if seconds not in INTERVAL_PRESET_SECONDS:
        text += (
            "\n\n<i>Свой интервал:</i>\n"
            f"<blockquote>{_format_interval(seconds)}</blockquote>"
        )
    return text, generate_interval_keyboard(
        seconds,
        back_callback=back_callback,
    )


def _batch_menu(
    channel_label: str,
    batch_size: int,
    back_callback: str = WIZARD_BACK_GENERATE,
):
    text = menu_ui.wizard_text(
        channel_label,
        "<b>Шаг 4.</b> Сколько черновиков создавать за цикл?\n"
        f"{menu_ui.format_hint('Для авто-режима всегда 1, для ручного — до 5.')}",
    )
    return text, generate_batch_keyboard(
        batch_size,
        back_callback=back_callback,
    )


def _mode_menu(
    channel_label: str,
    back_callback: str = WIZARD_BACK_BATCH,
):
    text = menu_ui.wizard_text(
        channel_label,
        "<b>Шаг 5.</b> Выбери режим публикации.",
    )
    return text, mode_keyboard(back_callback=back_callback)


def _quiet_menu(
    channel_label: str,
    data: dict,
    back_callback: str = WIZARD_BACK_MODE,
):
    choice = _quiet_choice(data)
    text = menu_ui.wizard_text(
        channel_label,
        "<b>Шаг 6.</b> Включать тихие часы (не публиковать)?",
    )
    if choice == "custom":
        range_label = _quiet_range_label(data)
        if range_label:
            text += (
                "\n\n<i>Свой интервал тихих часов:</i>\n"
                f"<blockquote>{range_label}</blockquote>"
            )
    return text, quiet_keyboard(choice, back_callback=back_callback)


def _source_links_menu(
    channel_label: str,
    show_source_links: int,
    back_callback: str = WIZARD_BACK_QUIET,
):
    text = menu_ui.wizard_text(
        channel_label,
        "<b>Шаг 7.</b> Показывать внизу поста ссылку на источник?",
    )
    text += (
        "\n\n"
        + menu_ui.format_bullet(
            "Сейчас",
            _source_links_label(show_source_links),
        )
    )
    return text, source_links_keyboard(
        show_source_links,
        back_callback=back_callback,
    )


def _quiet_times(data: dict) -> tuple[time, time] | None:
    if not data.get("quiet_enabled"):
        return None
    from_raw = data.get("quiet_from")
    to_raw = data.get("quiet_to")
    if not from_raw or not to_raw:
        return None
    try:
        return time.fromisoformat(from_raw), time.fromisoformat(to_raw)
    except ValueError:
        return None


def _quiet_choice(data: dict) -> str:
    times = _quiet_times(data)
    if times is None:
        return "off"
    for choice, preset in QUIET_PRESETS.items():
        if times == preset:
            return choice
    return "custom"


def _quiet_range_label(data: dict) -> str | None:
    times = _quiet_times(data)
    if times is None:
        return None
    quiet_from, quiet_to = times
    return (
        f"{quiet_from.strftime('%H:%M')}–"
        f"{quiet_to.strftime('%H:%M')}"
    )


@router.callback_query(F.data.startswith("topic:"), SettingsStates.choosing_topics)
async def toggle_topic(callback: types.CallbackQuery, state: FSMContext) -> None:
    topic_code = callback.data.split(":", 1)[1]
    data = await state.get_data()
    selected = set(data.get("topics", []))

    if topic_code == "all":
        if topic_code in selected:
            selected.remove(topic_code)
        else:
            selected = {topic_code}
    else:
        selected.discard("all")
        if topic_code in selected:
            selected.remove(topic_code)
        else:
            selected.add(topic_code)
    await state.update_data(topics=list(selected))

    async with session_factory() as session:
        topics = await repos.get_active_topics(session)

    await callback.message.edit_reply_markup(
        reply_markup=topics_keyboard(
            selected,
            topics,
            back_callback="menu:settings",
        )
    )
    await callback.answer()


@router.callback_query(F.data == "topics:done", SettingsStates.choosing_topics)
async def finish_topic_selection(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    selected = set(data.get("topics", []))
    channel_label = data.get("channel_label", "текущий канал")
    if not selected:
        await callback.answer(
            f"Канал «{channel_label}»: выбери хотя бы одну тему",
            show_alert=True,
        )
        return

    await state.set_state(SettingsStates.choosing_collect_interval)
    collect_interval_sec = int(data.get("collect_interval_sec") or 120)
    text, keyboard = _collect_interval_menu(
        channel_label,
        collect_interval_sec,
    )
    await callback.message.edit_text(
        text,
        reply_markup=keyboard,
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(
    F.data.startswith("cint:"),
    SettingsStates.choosing_collect_interval,
)
async def choose_collect_interval(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    action = callback.data.split(":", 1)[1]
    data = await state.get_data()
    channel_label = data.get("channel_label", "текущий канал")
    if action == "done":
        await state.set_state(SettingsStates.choosing_generate_interval)
        generate_interval_sec = int(data.get("generate_interval_sec") or 900)
        text, keyboard = _generate_interval_menu(
            channel_label,
            generate_interval_sec,
        )
        await callback.message.edit_text(
            text,
            reply_markup=keyboard,
            parse_mode="HTML",
        )
        await callback.answer()
        return

    if action == "custom":
        await state.set_state(
            SettingsStates.choosing_collect_interval_custom
        )
        await callback.message.answer(
            menu_ui.wizard_text(
                channel_label,
                "<b>Шаг 2.</b> Пришли интервал сбора в минутах "
                f"({INTERVAL_MIN_MINUTES}–"
                f"{INTERVAL_MAX_MINUTES}). "
                "Максимум — 24 часа.",
            ),
            reply_markup=menu_back_keyboard(WIZARD_BACK_TOPICS),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    seconds = int(action)
    if not (
        INTERVAL_MIN_SECONDS
        <= seconds
        <= INTERVAL_MAX_SECONDS
    ):
        await callback.answer("Некорректный интервал", show_alert=True)
        return
    await state.update_data(collect_interval_sec=seconds)
    text, keyboard = _collect_interval_menu(channel_label, seconds)
    await callback.message.edit_text(
        text,
        reply_markup=keyboard,
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(SettingsStates.choosing_collect_interval_custom)
async def receive_collect_interval_custom(
    message: types.Message,
    state: FSMContext,
) -> None:
    text = (message.text or "").strip()
    if not text.isdigit():
        await message.answer(
            "Нужно целое число минут от "
            f"{INTERVAL_MIN_MINUTES} до "
            f"{INTERVAL_MAX_MINUTES}.",
            reply_markup=menu_back_keyboard(WIZARD_BACK_TOPICS),
        )
        return

    minutes = int(text)
    if not (
        INTERVAL_MIN_MINUTES
        <= minutes
        <= INTERVAL_MAX_MINUTES
    ):
        await message.answer(
            "Интервал должен быть от "
            f"{INTERVAL_MIN_MINUTES} минут до 24 часов "
            f"({INTERVAL_MAX_MINUTES} минут).",
            reply_markup=menu_back_keyboard(WIZARD_BACK_TOPICS),
        )
        return

    seconds = minutes * 60
    data = await state.get_data()
    channel_label = data.get("channel_label", "текущий канал")
    await state.update_data(collect_interval_sec=seconds)
    await state.set_state(SettingsStates.choosing_collect_interval)

    text, keyboard = _collect_interval_menu(channel_label, seconds)
    await message.answer(
        text,
        reply_markup=keyboard,
        parse_mode="HTML",
    )


@router.callback_query(
    F.data.startswith("gint:"),
    SettingsStates.choosing_generate_interval,
)
async def choose_generate_interval(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    action = callback.data.split(":", 1)[1]
    data = await state.get_data()
    channel_label = data.get("channel_label", "текущий канал")
    if action == "done":
        await state.set_state(SettingsStates.choosing_generate_batch)
        batch_size = int(data.get("generate_batch_size") or 5)
        text, keyboard = _batch_menu(channel_label, batch_size)
        await callback.message.edit_text(
            text,
            reply_markup=keyboard,
            parse_mode="HTML",
        )
        await callback.answer()
        return

    if action == "custom":
        await state.set_state(
            SettingsStates.choosing_generate_interval_custom
        )
        await callback.message.answer(
            menu_ui.wizard_text(
                channel_label,
                "<b>Шаг 3.</b> Пришли интервал генерации в минутах "
                f"({INTERVAL_MIN_MINUTES}–"
                f"{INTERVAL_MAX_MINUTES}). "
                "Максимум — 24 часа.",
            ),
            reply_markup=menu_back_keyboard(WIZARD_BACK_COLLECT),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    seconds = int(action)
    if not (
        INTERVAL_MIN_SECONDS
        <= seconds
        <= INTERVAL_MAX_SECONDS
    ):
        await callback.answer("Некорректный интервал", show_alert=True)
        return
    await state.update_data(generate_interval_sec=seconds)
    text, keyboard = _generate_interval_menu(channel_label, seconds)
    await callback.message.edit_text(
        text,
        reply_markup=keyboard,
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(SettingsStates.choosing_generate_interval_custom)
async def receive_generate_interval_custom(
    message: types.Message,
    state: FSMContext,
) -> None:
    text = (message.text or "").strip()
    if not text.isdigit():
        await message.answer(
            "Нужно целое число минут от "
            f"{INTERVAL_MIN_MINUTES} до "
            f"{INTERVAL_MAX_MINUTES}.",
            reply_markup=menu_back_keyboard(WIZARD_BACK_COLLECT),
        )
        return

    minutes = int(text)
    if not (
        INTERVAL_MIN_MINUTES
        <= minutes
        <= INTERVAL_MAX_MINUTES
    ):
        await message.answer(
            "Интервал должен быть от "
            f"{INTERVAL_MIN_MINUTES} минут до 24 часов "
            f"({INTERVAL_MAX_MINUTES} минут).",
            reply_markup=menu_back_keyboard(WIZARD_BACK_COLLECT),
        )
        return

    seconds = minutes * 60
    data = await state.get_data()
    channel_label = data.get("channel_label", "текущий канал")
    await state.update_data(generate_interval_sec=seconds)
    await state.set_state(SettingsStates.choosing_generate_interval)

    text, keyboard = _generate_interval_menu(channel_label, seconds)
    await message.answer(
        text,
        reply_markup=keyboard,
        parse_mode="HTML",
    )


@router.callback_query(
    F.data.startswith("gbatch:"),
    SettingsStates.choosing_generate_batch,
)
async def choose_generate_batch(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    action = callback.data.split(":", 1)[1]
    data = await state.get_data()
    channel_label = data.get("channel_label", "текущий канал")
    if action == "done":
        await state.set_state(SettingsStates.choosing_mode)
        text, keyboard = _mode_menu(channel_label)
        await callback.message.edit_text(
            text,
            reply_markup=keyboard,
            parse_mode="HTML",
        )
        await callback.answer()
        return

    batch_size = int(action)
    await state.update_data(generate_batch_size=batch_size)
    await callback.message.edit_reply_markup(
        reply_markup=generate_batch_keyboard(
            batch_size,
            back_callback=WIZARD_BACK_GENERATE,
        )
    )
    await callback.answer()


@router.callback_query(F.data.startswith("mode:"), SettingsStates.choosing_mode)
async def choose_mode(callback: types.CallbackQuery, state: FSMContext) -> None:
    mode = callback.data.split(":")[1]
    await state.update_data(mode=mode)
    data = await state.get_data()
    channel_label = data.get("channel_label", "текущий канал")
    await state.set_state(SettingsStates.choosing_quiet)
    text, keyboard = _quiet_menu(channel_label, data)
    await callback.message.edit_text(
        text,
        reply_markup=keyboard,
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data.startswith("quiet:"), SettingsStates.choosing_quiet)
async def choose_quiet(callback: types.CallbackQuery, state: FSMContext) -> None:
    option = callback.data.split(":")[1]
    data = await state.get_data()
    channel_label = data.get("channel_label", "текущий канал")

    if option == "done":
        await state.set_state(SettingsStates.choosing_source_links)
        show_source_links = 1 if data.get("show_source_links") else 0
        text, keyboard = _source_links_menu(
            channel_label,
            show_source_links,
        )
        await callback.message.edit_text(
            text,
            reply_markup=keyboard,
            parse_mode="HTML",
        )
        await callback.answer()
        return

    if option == "custom":
        await state.set_state(SettingsStates.choosing_quiet_custom)
        await callback.message.answer(
            menu_ui.wizard_text(
                channel_label,
                "<b>Шаг 6.</b> Пришли тихие часы в формате "
                "<code>ЧЧ:ММ–ЧЧ:ММ</code>, например "
                "<code>22:30–07:00</code>.",
            ),
            reply_markup=menu_back_keyboard(WIZARD_BACK_MODE),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    quiet_enabled = 0
    quiet_from = None
    quiet_to = None
    preset = QUIET_PRESETS.get(option)
    if preset is not None:
        quiet_enabled = 1
        quiet_from, quiet_to = preset
    await state.update_data(
        quiet_enabled=quiet_enabled,
        quiet_from=quiet_from.isoformat() if quiet_from else None,
        quiet_to=quiet_to.isoformat() if quiet_to else None,
    )
    await state.set_state(SettingsStates.choosing_quiet)
    updated = await state.get_data()
    text, keyboard = _quiet_menu(channel_label, updated)
    await callback.message.edit_text(
        text,
        reply_markup=keyboard,
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(SettingsStates.choosing_quiet_custom)
async def receive_quiet_custom(
    message: types.Message,
    state: FSMContext,
) -> None:
    text = (message.text or "").strip()
    match = QUIET_TIME_RE.match(text)
    if match is None:
        await message.answer(
            "Нужен интервал в формате ЧЧ:ММ–ЧЧ:ММ, "
            "например 22:30–07:00.",
            reply_markup=menu_back_keyboard(WIZARD_BACK_MODE),
        )
        return

    start_hour, start_minute, end_hour, end_minute = (
        int(value) for value in match.groups()
    )
    if not (
        0 <= start_hour <= 23
        and 0 <= start_minute <= 59
        and 0 <= end_hour <= 23
        and 0 <= end_minute <= 59
    ):
        await message.answer(
            "Проверь время: часы должны быть 00–23, минуты 00–59.",
            reply_markup=menu_back_keyboard(WIZARD_BACK_MODE),
        )
        return

    quiet_from = time(start_hour, start_minute)
    quiet_to = time(end_hour, end_minute)
    if quiet_from == quiet_to:
        await message.answer(
            "Начало и конец тихих часов не должны совпадать.",
            reply_markup=menu_back_keyboard(WIZARD_BACK_MODE),
        )
        return

    data = await state.get_data()
    channel_label = data.get("channel_label", "текущий канал")
    await state.update_data(
        quiet_enabled=1,
        quiet_from=quiet_from.isoformat(),
        quiet_to=quiet_to.isoformat(),
    )
    await state.set_state(SettingsStates.choosing_quiet)
    updated = await state.get_data()
    text, keyboard = _quiet_menu(channel_label, updated)
    await message.answer(
        text,
        reply_markup=keyboard,
        parse_mode="HTML",
    )


@router.callback_query(
    F.data == "slinks:toggle",
    SettingsStates.choosing_source_links,
)
async def toggle_source_links(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    show_source_links = 0 if data.get("show_source_links") else 1
    await state.update_data(show_source_links=show_source_links)
    channel_label = data.get("channel_label", "текущий канал")
    text, keyboard = _source_links_menu(
        channel_label,
        show_source_links,
    )
    await callback.message.edit_text(
        text,
        reply_markup=keyboard,
        parse_mode="HTML",
    )
    await callback.answer(
        "Ссылки включены" if show_source_links else "Ссылки выключены"
    )


@router.callback_query(
    F.data == "slinks:done",
    SettingsStates.choosing_source_links,
)
async def finish_source_links(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    show_source_links = 1 if data.get("show_source_links") else 0
    channel_id = data["channel_id"]
    channel_label = data.get("channel_label", "текущий канал")
    topic_codes = data.get("topics", [])
    collect_interval_sec = data.get("collect_interval_sec", 120)
    generate_interval_sec = data.get("generate_interval_sec", 900)
    generate_batch_size = int(data.get("generate_batch_size") or 5)
    mode = data.get("mode", "manual")
    quiet_enabled = data.get("quiet_enabled", 0)
    quiet_from_raw = data.get("quiet_from")
    quiet_to_raw = data.get("quiet_to")
    quiet_from = (
        time.fromisoformat(quiet_from_raw) if quiet_from_raw else None
    )
    quiet_to = time.fromisoformat(quiet_to_raw) if quiet_to_raw else None

    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=callback.from_user.id,
            tg_chat_id=callback.message.chat.id,
            username=callback.from_user.username,
            first_name=callback.from_user.first_name,
        )
        try:
            await repos.require_role(
                session,
                client_id,
                channel_id,
                roles=("owner",),
            )
        except repos.AccessDenied:
            await session.rollback()
            await state.clear()
            await callback.answer(
                f"Канал «{channel_label}»: изменять настройки может только владелец.",
                show_alert=True,
            )
            return
        try:
            await repos.save_settings(
                session,
                channel_id,
                mode=mode,
                collect_interval_sec=collect_interval_sec,
                generate_interval_sec=generate_interval_sec,
                generate_batch_size=generate_batch_size,
                quiet_enabled=quiet_enabled,
                quiet_from=quiet_from,
                quiet_to=quiet_to,
                show_source_links=show_source_links,
            )
            await repos.set_channel_topics(session, channel_id, topic_codes)
            await repos.set_job_status(
                session,
                channel_id,
                status="scheduled",
                next_run_at=utcnow(),
            )
            await session.commit()
        except repos.TopicSelectionError as exc:
            await session.rollback()
            await callback.answer(str(exc), show_alert=True)
            return

    if quiet_enabled and quiet_from and quiet_to:
        quiet_label = (
            f"тихие часы {quiet_from.strftime('%H:%M')}–"
            f"{quiet_to.strftime('%H:%M')}"
        )
    else:
        quiet_label = "тихие часы выключены"
    links_label = _source_links_label(show_source_links)
    batch_label = (
        f", драфтов/цикл: {generate_batch_size}" if mode == "manual" else ""
    )

    await state.clear()
    await callback.message.edit_text(
        "✅ <b>Настройка завершена</b>\n"
        f"{menu_ui.format_hint('«' + html.escape(channel_label) + '»')}\n\n"
        "<blockquote>"
        f"Сбор: {_format_interval(collect_interval_sec)}\n"
        f"Генерация: {_format_interval(generate_interval_sec)}\n"
        f"Режим: {menu_ui.mode_label(mode)}{batch_label}\n"
        f"Тихие часы: {quiet_label}\n"
        f"Ссылки: {links_label}"
        "</blockquote>\n\n"
        f"{menu_ui.format_hint('Воркер скоро начнёт сбор и генерацию по выбранным темам.')}",
        reply_markup=menu_back_keyboard("menu:settings"),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data.startswith("wizard:back:"))
async def wizard_back(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    step = callback.data.split(":", 2)[2]
    data = await state.get_data()
    channel_label = data.get("channel_label")
    if not channel_label:
        await callback.answer(
            "Сценарий устарел. Откройте /settings заново.",
            show_alert=True,
        )
        return

    if step == "topics":
        await state.set_state(SettingsStates.choosing_topics)
        async with session_factory() as session:
            topics = await repos.get_active_topics(session)
        selected = set(data.get("topics", []))
        text, keyboard = _topics_menu(channel_label, selected, topics)
    elif step == "collect":
        await state.set_state(SettingsStates.choosing_collect_interval)
        seconds = int(data.get("collect_interval_sec") or 120)
        text, keyboard = _collect_interval_menu(channel_label, seconds)
    elif step == "generate":
        await state.set_state(SettingsStates.choosing_generate_interval)
        seconds = int(data.get("generate_interval_sec") or 900)
        text, keyboard = _generate_interval_menu(channel_label, seconds)
    elif step == "batch":
        await state.set_state(SettingsStates.choosing_generate_batch)
        batch_size = int(data.get("generate_batch_size") or 5)
        text, keyboard = _batch_menu(channel_label, batch_size)
    elif step == "mode":
        await state.set_state(SettingsStates.choosing_mode)
        text, keyboard = _mode_menu(channel_label)
    elif step == "quiet":
        await state.set_state(SettingsStates.choosing_quiet)
        text, keyboard = _quiet_menu(channel_label, data)
    else:
        await callback.answer("Некорректная кнопка", show_alert=True)
        return

    await callback.message.edit_text(
        text,
        reply_markup=keyboard,
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(Command("sleep"))
async def cmd_sleep(message: types.Message, state: FSMContext) -> None:
    await state.clear()
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=message.from_user.id,
            tg_chat_id=message.chat.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        channel = await repos.resolve_active_channel(session, client_id)
        if channel is None:
            await session.commit()
            await message.answer("Сначала выбери канал: /connect или /list")
            return
        try:
            await repos.require_role(
                session,
                client_id,
                channel.id,
                roles=("owner", "admin"),
            )
        except repos.AccessDenied:
            await session.commit()
            await message.answer(
                f"Канал «{channel.title or channel.username}»: нет доступа "
                "к режиму сна."
            )
            return

        settings = await repos.get_channel_settings(session, channel.id)
        current = settings.sleep_enabled if settings else 0
        sleep_enabled = 0 if current else 1
        await repos.save_settings(
            session,
            channel.id,
            sleep_enabled=sleep_enabled,
        )
        if not sleep_enabled and channel.status == "active":
            await repos.set_job_status(
                session,
                channel.id,
                status="scheduled",
                next_run_at=utcnow(),
            )
        await session.commit()
        channel_label = channel.title or channel.username or str(channel.id)

    if sleep_enabled:
        await message.answer(
            "😴 <b>Режим сна</b>\n"
            f"{menu_ui.format_hint('«' + html.escape(channel_label) + '»')}\n\n"
            "Режим сна включён. Новые посты автоматически не генерируются, "
            "сбор новостей продолжается.\n\n"
            f"{menu_ui.format_hint('Ручное создание постов и согласование доступны. Выключить: /sleep')}",
            parse_mode="HTML",
        )
    else:
        await message.answer(
            "☀️ <b>Режим сна</b>\n"
            f"{menu_ui.format_hint('«' + html.escape(channel_label) + '»')}\n\n"
            "Режим сна выключен. Генерация возобновлена — ближайший цикл "
            "запустится сразу.",
            parse_mode="HTML",
        )


__all__ = ["router"]

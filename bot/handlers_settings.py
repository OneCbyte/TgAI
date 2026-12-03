import html
import re
from datetime import time

from aiogram import F, Router, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext

from bot import menu as menu_ui
from bot.content_common import channel_label
from bot.deps import session_factory
from bot.keyboards import (
    INTERVAL_PRESET_SECONDS,
    PUBLICATION_BACK,
    PUBLICATION_BATCH,
    PUBLICATION_BATCH_PREFIX,
    PUBLICATION_MODE_PREFIX,
    SCHEDULE_BACK,
    SCHEDULE_COLLECT,
    SCHEDULE_GENERATE,
    SCHEDULE_QUIET,
    SOURCE_LINKS_SET_PREFIX,
    collect_interval_keyboard,
    generate_interval_keyboard,
    menu_back_keyboard,
    publication_batch_keyboard,
    publication_keyboard,
    quiet_keyboard,
    schedule_keyboard,
    source_links_keyboard,
    topics_keyboard,
)
from bot.states import SettingsStates
from bot.ui import safe_edit_text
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


def _format_interval(seconds: int) -> str:
    return menu_ui.format_interval(seconds)


def _topics_menu(
    label: str,
    selected: set[str],
    topics: list,
):
    text = menu_ui.wizard_text(
        label,
        "<b>Рубрики.</b> Выбери темы (можно несколько):",
    )
    return text, topics_keyboard(
        selected,
        topics,
        back_callback="menu:settings",
    )


def _schedule_text(label: str, settings) -> str:
    return (
        "🕒 <b>Расписание</b>\n"
        f"{menu_ui.format_hint('«' + html.escape(label) + '»')}\n\n"
        f"{menu_ui.format_bullet('Сбор по рубрике (общий)', _format_interval(getattr(settings, 'collect_interval_sec', 120)))}\n"
        f"{menu_ui.format_bullet('Генерация постов', _format_interval(getattr(settings, 'generate_interval_sec', 900)))}\n"
        f"{menu_ui.format_bullet('Тихие часы', menu_ui.quiet_label(settings))}"
    )


def _quiet_choice(data: dict) -> str:
    times = _quiet_times(data)
    if times is None:
        return "off"
    for choice, preset in QUIET_PRESETS.items():
        if times == preset:
            return choice
    return "custom"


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


def _quiet_range_label(data: dict) -> str | None:
    times = _quiet_times(data)
    if times is None:
        return None
    quiet_from, quiet_to = times
    return (
        f"{quiet_from.strftime('%H:%M')}–"
        f"{quiet_to.strftime('%H:%M')}"
    )


def _quiet_text(label: str, data: dict) -> str:
    choice = _quiet_choice(data)
    times = _quiet_times(data)
    current = (
        f"{times[0].strftime('%H:%M')}–{times[1].strftime('%H:%M')}"
        if times is not None
        else "выключены"
    )
    text = (
        "☀️ <b>Тихие часы</b>\n"
        f"{menu_ui.format_hint('«' + html.escape(label) + '»')}\n\n"
        f"{menu_ui.format_bullet('Сейчас', current)}"
    )
    if choice == "custom":
        range_label = _quiet_range_label(data)
        if range_label:
            text += f"\n\n<blockquote>{range_label}</blockquote>"
    return text


def _interval_text(kind: str, label: str, seconds: int) -> str:
    title = (
        "Сбор по рубрике (общий)"
        if kind == "collect"
        else "Генерация постов"
    )
    text = (
        f"{'🕒' if kind == 'collect' else '✍️'} <b>{title}</b>\n"
        f"{menu_ui.format_hint('«' + html.escape(label) + '»')}\n\n"
        f"{menu_ui.format_bullet('Сейчас', _format_interval(seconds))}"
    )
    if kind == "collect":
        text += (
            "\n\n"
            + menu_ui.format_hint(
                "Частота сбора общая для рубрики: применяется самый "
                "короткий интервал среди каналов."
            )
        )
    if seconds not in INTERVAL_PRESET_SECONDS:
        text += f"\n\n<blockquote>{_format_interval(seconds)}</blockquote>"
    return text


def _interval_keyboard(kind: str, seconds: int):
    if kind == "collect":
        return collect_interval_keyboard(
            seconds,
            back_callback=SCHEDULE_BACK,
        )
    return generate_interval_keyboard(
        seconds,
        back_callback=SCHEDULE_BACK,
    )


def _publication_text(label: str, settings) -> str:
    mode = getattr(settings, "mode", None) or "manual"
    batch_size = getattr(settings, "generate_batch_size", None) or 5
    effective = batch_size if mode == "manual" else 1
    hint = (
        "В авторежиме публикуется 1 черновик за цикл."
        if mode == "auto"
        else "В ручном режиме черновики ждут проверки."
    )
    return (
        "📣 <b>Режим публикации</b>\n"
        f"{menu_ui.format_hint('«' + html.escape(label) + '»')}\n\n"
        f"{menu_ui.format_bullet('Сейчас', menu_ui.mode_label(mode))}\n"
        f"{menu_ui.format_bullet('Черновиков за цикл', str(batch_size))}\n\n"
        f"{menu_ui.format_hint(hint + f' Эффективно: {effective}.')}"
    )


def _links_text(label: str, show_source_links: int) -> str:
    return (
        "🔗 <b>Ссылки на источники</b>\n"
        f"{menu_ui.format_hint('«' + html.escape(label) + '»')}\n\n"
        f"{menu_ui.format_bullet('Сейчас', 'показывать' if show_source_links else 'не показывать')}"
    )


async def _load_settings(channel_id: int):
    async with session_factory() as session:
        settings = await repos.get_channel_settings(session, channel_id)
        await session.commit()
    return settings


async def _channel_from_state(
    session,
    user,
    chat_id: int,
    channel_id: int | None,
):
    if channel_id is None:
        return None, "Сценарий устарел. Откройте /settings заново."
    client_id = await repos.upsert_client(
        session,
        tg_user_id=user.id,
        tg_chat_id=chat_id,
        username=user.username,
        first_name=user.first_name,
    )
    channel = await repos.get_channel_by_id(session, channel_id)
    if channel is None:
        return None, "Канал не найден. Откройте /settings заново."
    try:
        await repos.require_role(
            session,
            client_id,
            channel.id,
            roles=("owner",),
        )
    except repos.AccessDenied:
        return (
            None,
            f"Канал «{channel_label(channel)}»: изменять может "
            "только владелец.",
        )
    return channel, None


async def _save_current(
    callback: types.CallbackQuery,
    state: FSMContext,
    **values,
):
    data = await state.get_data()
    async with session_factory() as session:
        channel, error = await _channel_from_state(
            session,
            callback.from_user,
            callback.message.chat.id,
            data.get("channel_id"),
        )
        if error:
            await session.commit()
            await callback.answer(error, show_alert=True)
            return None
        await repos.save_settings(session, channel.id, **values)
        await session.commit()
        label = channel_label(channel)
    return label


async def _edit_settings_page(
    callback: types.CallbackQuery,
    state: FSMContext,
    page: int,
) -> None:
    await state.clear()
    async with session_factory() as session:
        context = await menu_ui.load_menu_context(
            session,
            callback.from_user,
            callback.message.chat.id,
        )
        await session.commit()
    await safe_edit_text(callback.message, 
        menu_ui.settings_text(context, page),
        reply_markup=menu_ui.settings_keyboard(context, page),
        parse_mode="HTML",
    )


async def open_topics(
    message: types.Message,
    state: FSMContext,
    context: dict,
) -> None:
    await state.set_state(SettingsStates.choosing_topics)
    channel = context["channel"]
    label = channel_label(channel)
    selected = [topic.code for topic in context.get("topics", [])]
    await state.update_data(
        channel_id=channel.id,
        channel_label=label,
        topics=selected,
    )
    async with session_factory() as session:
        topics = await repos.get_active_topics(session)
        await session.commit()
    text, keyboard = _topics_menu(label, set(selected), topics)
    await message.answer(text, reply_markup=keyboard, parse_mode="HTML")


async def open_schedule(
    message: types.Message,
    state: FSMContext,
    context: dict,
) -> None:
    channel = context["channel"]
    label = channel_label(channel)
    await state.set_state(SettingsStates.schedule_menu)
    await state.update_data(channel_id=channel.id, channel_label=label)
    await message.answer(
        _schedule_text(label, context["settings"]),
        reply_markup=schedule_keyboard(back_callback="menu:settings"),
        parse_mode="HTML",
    )


async def open_links(
    message: types.Message,
    state: FSMContext,
    context: dict,
) -> None:
    channel = context["channel"]
    label = channel_label(channel)
    show_links = getattr(context["settings"], "show_source_links", 0) or 0
    await state.set_state(SettingsStates.choosing_source_links)
    await state.update_data(channel_id=channel.id, channel_label=label)
    await message.answer(
        _links_text(label, show_links),
        reply_markup=source_links_keyboard(
            show_links,
            back_callback="menu:settings",
        ),
        parse_mode="HTML",
    )


async def open_publication(
    message: types.Message,
    state: FSMContext,
    context: dict,
) -> None:
    channel = context["channel"]
    label = channel_label(channel)
    await state.set_state(SettingsStates.choosing_publication)
    await state.update_data(channel_id=channel.id, channel_label=label)
    await message.answer(
        _publication_text(label, context["settings"]),
        reply_markup=publication_keyboard(
            getattr(context["settings"], "mode", None) or "manual",
            back_callback="menu:settings",
        ),
        parse_mode="HTML",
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
        await session.commit()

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
    label = data.get("channel_label", "текущий канал")
    if not selected:
        await callback.answer(
            f"Канал «{label}»: выбери хотя бы одну тему",
            show_alert=True,
        )
        return

    async with session_factory() as session:
        channel, error = await _channel_from_state(
            session,
            callback.from_user,
            callback.message.chat.id,
            data.get("channel_id"),
        )
        if error:
            await session.commit()
            await callback.answer(error, show_alert=True)
            return
        try:
            await repos.set_channel_topics(
                session,
                channel.id,
                list(selected),
            )
            await repos.set_job_status(
                session,
                channel.id,
                status="scheduled",
                next_run_at=utcnow(),
            )
            await session.commit()
        except (repos.TopicSelectionError, ValueError) as exc:
            await session.rollback()
            await callback.answer(str(exc), show_alert=True)
            return
        except Exception:
            await session.rollback()
            raise

    await state.clear()
    await _edit_settings_page(callback, state, 1)
    await callback.answer("Рубрики сохранены")


@router.callback_query(F.data == SCHEDULE_BACK)
async def schedule_back(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    channel_id = data.get("channel_id")
    label = data.get("channel_label", "текущий канал")
    if channel_id is None:
        await callback.answer(
            "Сценарий устарел. Откройте /settings заново.",
            show_alert=True,
        )
        return
    settings = await _load_settings(channel_id)
    await state.set_state(SettingsStates.schedule_menu)
    await safe_edit_text(callback.message, 
        _schedule_text(label, settings),
        reply_markup=schedule_keyboard(back_callback="menu:settings"),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == SCHEDULE_QUIET)
async def schedule_quiet(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    channel_id = data.get("channel_id")
    label = data.get("channel_label", "текущий канал")
    if channel_id is None:
        await callback.answer(
            "Сценарий устарел. Откройте /settings заново.",
            show_alert=True,
        )
        return
    settings = await _load_settings(channel_id)
    quiet_enabled = getattr(settings, "quiet_enabled", 0) or 0
    quiet_from = getattr(settings, "quiet_from", None)
    quiet_to = getattr(settings, "quiet_to", None)
    view = {
        "quiet_enabled": quiet_enabled,
        "quiet_from": quiet_from.isoformat() if quiet_from else None,
        "quiet_to": quiet_to.isoformat() if quiet_to else None,
    }
    await state.set_state(SettingsStates.choosing_quiet)
    await safe_edit_text(callback.message, 
        _quiet_text(label, view),
        reply_markup=quiet_keyboard(
            _quiet_choice(view),
            back_callback=SCHEDULE_BACK,
        ),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == SCHEDULE_COLLECT)
async def schedule_collect(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    channel_id = data.get("channel_id")
    label = data.get("channel_label", "текущий канал")
    if channel_id is None:
        await callback.answer(
            "Сценарий устарел. Откройте /settings заново.",
            show_alert=True,
        )
        return
    settings = await _load_settings(channel_id)
    seconds = int(getattr(settings, "collect_interval_sec", 120) or 120)
    await state.set_state(SettingsStates.choosing_collect_interval)
    await safe_edit_text(callback.message, 
        _interval_text("collect", label, seconds),
        reply_markup=_interval_keyboard("collect", seconds),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == SCHEDULE_GENERATE)
async def schedule_generate(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    channel_id = data.get("channel_id")
    label = data.get("channel_label", "текущий канал")
    if channel_id is None:
        await callback.answer(
            "Сценарий устарел. Откройте /settings заново.",
            show_alert=True,
        )
        return
    settings = await _load_settings(channel_id)
    seconds = int(getattr(settings, "generate_interval_sec", 900) or 900)
    await state.set_state(SettingsStates.choosing_generate_interval)
    await safe_edit_text(callback.message, 
        _interval_text("generate", label, seconds),
        reply_markup=_interval_keyboard("generate", seconds),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data.startswith("cint:"))
async def choose_collect_interval(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    action = callback.data.split(":", 1)[1]
    data = await state.get_data()
    label = data.get("channel_label", "текущий канал")
    if action == "done":
        await schedule_back(callback, state)
        return
    if action == "custom":
        await state.set_state(
            SettingsStates.choosing_collect_interval_custom
        )
        await callback.message.answer(
            menu_ui.wizard_text(
                label,
                "<b>Сбор по рубрике.</b> Пришли интервал сбора в минутах "
                f"({INTERVAL_MIN_MINUTES}–"
                f"{INTERVAL_MAX_MINUTES}). "
                "Максимум — 24 часа. Частота общая для рубрики: "
                "применяется самый короткий интервал среди каналов.",
            ),
            reply_markup=menu_back_keyboard(SCHEDULE_COLLECT),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    if not action.isdigit():
        await callback.answer("Некорректный интервал", show_alert=True)
        return

    seconds = int(action)
    if not INTERVAL_MIN_SECONDS <= seconds <= INTERVAL_MAX_SECONDS:
        await callback.answer("Некорректный интервал", show_alert=True)
        return
    saved_label = await _save_current(
        callback,
        state,
        collect_interval_sec=seconds,
    )
    if saved_label is None:
        return
    await state.set_state(SettingsStates.choosing_collect_interval)
    await safe_edit_text(callback.message, 
        _interval_text("collect", saved_label, seconds),
        reply_markup=_interval_keyboard("collect", seconds),
        parse_mode="HTML",
    )
    await callback.answer("Сохранено")


@router.message(SettingsStates.choosing_collect_interval_custom)
async def receive_collect_interval_custom(
    message: types.Message,
    state: FSMContext,
) -> None:
    text = (message.text or "").strip()
    if not text.isdigit():
        await message.answer(
            "Нужно целое число минут от "
            f"{INTERVAL_MIN_MINUTES} до {INTERVAL_MAX_MINUTES}.",
            reply_markup=menu_back_keyboard(SCHEDULE_COLLECT),
        )
        return

    minutes = int(text)
    if not INTERVAL_MIN_MINUTES <= minutes <= INTERVAL_MAX_MINUTES:
        await message.answer(
            "Интервал должен быть от "
            f"{INTERVAL_MIN_MINUTES} минут до 24 часов "
            f"({INTERVAL_MAX_MINUTES} минут).",
            reply_markup=menu_back_keyboard(SCHEDULE_COLLECT),
        )
        return

    seconds = minutes * 60
    data = await state.get_data()
    label = data.get("channel_label", "текущий канал")
    async with session_factory() as session:
        channel, error = await _channel_from_state(
            session,
            message.from_user,
            message.chat.id,
            data.get("channel_id"),
        )
        if error:
            await session.commit()
            await message.answer(error)
            return
        await repos.save_settings(
            session,
            channel.id,
            collect_interval_sec=seconds,
        )
        await session.commit()
        settings = await repos.get_channel_settings(session, channel.id)
        await session.commit()

    await state.set_state(SettingsStates.schedule_menu)
    await message.answer(
        _schedule_text(label, settings),
        reply_markup=schedule_keyboard(back_callback="menu:settings"),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("gint:"))
async def choose_generate_interval(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    action = callback.data.split(":", 1)[1]
    data = await state.get_data()
    label = data.get("channel_label", "текущий канал")
    if action == "done":
        await schedule_back(callback, state)
        return
    if action == "custom":
        await state.set_state(
            SettingsStates.choosing_generate_interval_custom
        )
        await callback.message.answer(
            menu_ui.wizard_text(
                label,
                "<b>Генерация постов.</b> Пришли интервал генерации "
                f"в минутах ({INTERVAL_MIN_MINUTES}–"
                f"{INTERVAL_MAX_MINUTES}). "
                "Максимум — 24 часа.",
            ),
            reply_markup=menu_back_keyboard(SCHEDULE_GENERATE),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    if not action.isdigit():
        await callback.answer("Некорректный интервал", show_alert=True)
        return

    seconds = int(action)
    if not INTERVAL_MIN_SECONDS <= seconds <= INTERVAL_MAX_SECONDS:
        await callback.answer("Некорректный интервал", show_alert=True)
        return
    saved_label = await _save_current(
        callback,
        state,
        generate_interval_sec=seconds,
    )
    if saved_label is None:
        return
    await state.set_state(SettingsStates.choosing_generate_interval)
    await safe_edit_text(callback.message, 
        _interval_text("generate", saved_label, seconds),
        reply_markup=_interval_keyboard("generate", seconds),
        parse_mode="HTML",
    )
    await callback.answer("Сохранено")


@router.message(SettingsStates.choosing_generate_interval_custom)
async def receive_generate_interval_custom(
    message: types.Message,
    state: FSMContext,
) -> None:
    text = (message.text or "").strip()
    if not text.isdigit():
        await message.answer(
            "Нужно целое число минут от "
            f"{INTERVAL_MIN_MINUTES} до {INTERVAL_MAX_MINUTES}.",
            reply_markup=menu_back_keyboard(SCHEDULE_GENERATE),
        )
        return

    minutes = int(text)
    if not INTERVAL_MIN_MINUTES <= minutes <= INTERVAL_MAX_MINUTES:
        await message.answer(
            "Интервал должен быть от "
            f"{INTERVAL_MIN_MINUTES} минут до 24 часов "
            f"({INTERVAL_MAX_MINUTES} минут).",
            reply_markup=menu_back_keyboard(SCHEDULE_GENERATE),
        )
        return

    seconds = minutes * 60
    data = await state.get_data()
    label = data.get("channel_label", "текущий канал")
    async with session_factory() as session:
        channel, error = await _channel_from_state(
            session,
            message.from_user,
            message.chat.id,
            data.get("channel_id"),
        )
        if error:
            await session.commit()
            await message.answer(error)
            return
        await repos.save_settings(
            session,
            channel.id,
            generate_interval_sec=seconds,
        )
        await session.commit()
        settings = await repos.get_channel_settings(session, channel.id)
        await session.commit()

    await state.set_state(SettingsStates.schedule_menu)
    await message.answer(
        _schedule_text(label, settings),
        reply_markup=schedule_keyboard(back_callback="menu:settings"),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("quiet:"), SettingsStates.choosing_quiet)
async def choose_quiet(callback: types.CallbackQuery, state: FSMContext) -> None:
    option = callback.data.split(":")[1]
    data = await state.get_data()
    label = data.get("channel_label", "текущий канал")

    if option == "done":
        await schedule_back(callback, state)
        return

    if option == "custom":
        await state.set_state(SettingsStates.choosing_quiet_custom)
        await callback.message.answer(
            menu_ui.wizard_text(
                label,
                "<b>Тихие часы.</b> Пришли интервал в формате "
                "<code>ЧЧ:ММ–ЧЧ:ММ</code>, например "
                "<code>22:30–07:00</code>.",
            ),
            reply_markup=menu_back_keyboard(SCHEDULE_QUIET),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    quiet_enabled = 0
    quiet_from = None
    quiet_to = None
    if option != "off" and option not in QUIET_PRESETS:
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
    preset = QUIET_PRESETS.get(option)
    if preset is not None:
        quiet_enabled = 1
        quiet_from, quiet_to = preset
    saved_label = await _save_current(
        callback,
        state,
        quiet_enabled=quiet_enabled,
        quiet_from=quiet_from,
        quiet_to=quiet_to,
    )
    if saved_label is None:
        return
    await state.set_state(SettingsStates.choosing_quiet)
    await state.update_data(
        quiet_enabled=quiet_enabled,
        quiet_from=quiet_from.isoformat() if quiet_from else None,
        quiet_to=quiet_to.isoformat() if quiet_to else None,
    )
    updated = await state.get_data()
    await safe_edit_text(callback.message, 
        _quiet_text(saved_label, updated),
        reply_markup=quiet_keyboard(
            _quiet_choice(updated),
            back_callback=SCHEDULE_BACK,
        ),
        parse_mode="HTML",
    )
    await callback.answer("Сохранено")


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
            reply_markup=menu_back_keyboard(SCHEDULE_QUIET),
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
            reply_markup=menu_back_keyboard(SCHEDULE_QUIET),
        )
        return

    quiet_from = time(start_hour, start_minute)
    quiet_to = time(end_hour, end_minute)
    if quiet_from == quiet_to:
        await message.answer(
            "Начало и конец тихих часов не должны совпадать.",
            reply_markup=menu_back_keyboard(SCHEDULE_QUIET),
        )
        return

    data = await state.get_data()
    label = data.get("channel_label", "текущий канал")
    async with session_factory() as session:
        channel, error = await _channel_from_state(
            session,
            message.from_user,
            message.chat.id,
            data.get("channel_id"),
        )
        if error:
            await session.commit()
            await message.answer(error)
            return
        await repos.save_settings(
            session,
            channel.id,
            quiet_enabled=1,
            quiet_from=quiet_from,
            quiet_to=quiet_to,
        )
        await session.commit()
        settings = await repos.get_channel_settings(session, channel.id)
        await session.commit()

    await state.set_state(SettingsStates.schedule_menu)
    await message.answer(
        _schedule_text(label, settings),
        reply_markup=schedule_keyboard(back_callback="menu:settings"),
        parse_mode="HTML",
    )


@router.callback_query(
    F.data.startswith(SOURCE_LINKS_SET_PREFIX),
    SettingsStates.choosing_source_links,
)
async def set_source_links(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    value = callback.data.rsplit(":", 1)[-1]
    if value not in ("0", "1"):
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
    show_source_links = int(value)
    saved_label = await _save_current(
        callback,
        state,
        show_source_links=show_source_links,
    )
    if saved_label is None:
        return
    await _edit_settings_page(callback, state, 1)
    await callback.answer(
        "Ссылки включены" if show_source_links else "Ссылки выключены"
    )


@router.callback_query(
    F.data.startswith(PUBLICATION_MODE_PREFIX),
    SettingsStates.choosing_publication,
)
async def choose_publication_mode(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    mode = callback.data.rsplit(":", 1)[-1]
    if mode not in ("manual", "auto"):
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
    saved_label = await _save_current(callback, state, mode=mode)
    if saved_label is None:
        return
    data = await state.get_data()
    channel_id = data.get("channel_id")
    settings = await _load_settings(channel_id) if channel_id else None
    await safe_edit_text(callback.message, 
        _publication_text(saved_label, settings),
        reply_markup=publication_keyboard(
            mode,
            back_callback="menu:settings",
        ),
        parse_mode="HTML",
    )
    await callback.answer("Сохранено")


@router.callback_query(
    F.data == PUBLICATION_BATCH,
    SettingsStates.choosing_publication,
)
async def publication_batch(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    channel_id = data.get("channel_id")
    label = data.get("channel_label", "текущий канал")
    if channel_id is None:
        await callback.answer(
            "Сценарий устарел. Откройте /settings заново.",
            show_alert=True,
        )
        return
    settings = await _load_settings(channel_id)
    batch_size = int(getattr(settings, "generate_batch_size", 5) or 5)
    await state.set_state(SettingsStates.choosing_publication_batch)
    await safe_edit_text(callback.message, 
        "📦 <b>Черновиков за цикл</b>\n"
        f"{menu_ui.format_hint('«' + html.escape(label) + '»')}\n\n"
        f"{menu_ui.format_bullet('Сейчас', str(batch_size))}\n"
        f"{menu_ui.format_hint('От 1 до 5. В авторежиме эффективно 1.')}",
        reply_markup=publication_batch_keyboard(batch_size),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(
    F.data.startswith(PUBLICATION_BATCH_PREFIX),
    SettingsStates.choosing_publication_batch,
)
async def choose_publication_batch(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    value = callback.data.rsplit(":", 1)[-1]
    if not value.isdigit() or not 1 <= int(value) <= 5:
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
    batch_size = int(value)
    saved_label = await _save_current(
        callback,
        state,
        generate_batch_size=batch_size,
    )
    if saved_label is None:
        return
    data = await state.get_data()
    channel_id = data.get("channel_id")
    settings = await _load_settings(channel_id) if channel_id else None
    await state.set_state(SettingsStates.choosing_publication)
    await safe_edit_text(callback.message, 
        _publication_text(saved_label, settings),
        reply_markup=publication_keyboard(
            getattr(settings, "mode", None) or "manual",
            back_callback="menu:settings",
        ),
        parse_mode="HTML",
    )
    await callback.answer("Сохранено")


@router.callback_query(F.data == PUBLICATION_BACK)
async def publication_back(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    channel_id = data.get("channel_id")
    label = data.get("channel_label", "текущий канал")
    if channel_id is None:
        await callback.answer(
            "Сценарий устарел. Откройте /settings заново.",
            show_alert=True,
        )
        return
    settings = await _load_settings(channel_id)
    await state.set_state(SettingsStates.choosing_publication)
    await safe_edit_text(callback.message, 
        _publication_text(label, settings),
        reply_markup=publication_keyboard(
            getattr(settings, "mode", None) or "manual",
            back_callback="menu:settings",
        ),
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


__all__ = [
    "router",
    "open_topics",
    "open_schedule",
    "open_links",
    "open_publication",
]

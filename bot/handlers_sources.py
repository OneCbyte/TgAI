import html
import logging

from aiogram import F, Router, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext

from bot import keyboards_sources as kb
from bot import menu as menu_ui
from bot.deps import session_factory
from bot.states import SourceStates
from bot.ui import callback_int, safe_edit_text
from db import repos
from parsers.telegram import (
    TelegramChannelError,
    TelegramSessionError,
    build_telegram_preview_parser,
)


logger = logging.getLogger(__name__)
router = Router()

SOURCE_STATUS_LABELS = {
    "active": "активен",
    "paused": "пауза",
    "error": "ошибка",
    "removed": "удалён",
}


def _truncate(value: str, limit: int = 120) -> str:
    value = " ".join(value.split())
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


def _normalize_username(value: str) -> str | None:
    raw = value.strip()
    if not raw:
        return None
    lowered = raw.lower()
    if lowered.startswith(("https://t.me/", "http://t.me/", "t.me/")):
        raw = lowered.split("t.me/", 1)[1]
    raw = raw.split("/", 1)[0].strip().lstrip("@")
    if not raw or raw.startswith("+") or raw == "joinchat":
        return None
    if not raw.replace("_", "").isalnum():
        return None
    return raw


async def _context(user, chat_id: int) -> dict:
    async with session_factory() as session:
        context = await menu_ui.load_menu_context(session, user, chat_id)
        await session.commit()
    return context


def _access_allowed(context: dict) -> bool:
    return context.get("role") in ("owner", "admin")


async def _access_callback(callback: types.CallbackQuery) -> dict | None:
    context = await _context(callback.from_user, callback.message.chat.id)
    if context["channel"] is None:
        await callback.answer("Сначала подключите канал", show_alert=True)
        return None
    if not _access_allowed(context):
        await callback.answer(
            "Источники доступны владельцу и администратору канала",
            show_alert=True,
        )
        return None
    return context


async def _state_context(
    state: FSMContext,
    user,
    chat_id: int,
) -> tuple[dict, dict] | None:
    data = await state.get_data()
    context = await _context(user, chat_id)
    if (
        context["channel"] is None
        or context["channel"].id != data.get("channel_id")
        or not _access_allowed(context)
    ):
        return None
    return data, context


def _channel_hint(context: dict) -> str:
    return menu_ui.format_hint(
        "«" + html.escape(menu_ui.channel_label(context["channel"])) + "»"
    )


def _source_title(source, telegram_source) -> str:
    if telegram_source is not None:
        return (
            telegram_source.title
            or telegram_source.username
            or source.display_name
            or source.code
        )
    return source.display_name or source.code


def _source_username(source, telegram_source) -> str:
    if telegram_source is not None and telegram_source.username:
        return f"@{telegram_source.username}"
    return source.code


def _source_status(source, telegram_source) -> str:
    if telegram_source is None:
        return "активен" if source.is_enabled else "выключен"
    return SOURCE_STATUS_LABELS.get(
        telegram_source.status,
        telegram_source.status,
    )


def _last_post_label(
    source,
    telegram_source,
    timezone_name: str | None,
    last_post_at=None,
) -> str:
    value = last_post_at
    if value is None and telegram_source is not None:
        value = telegram_source.last_parsed_at
    value = value or source.last_parsed_at
    return menu_ui.format_local_dt(value, timezone_name, empty="—")


async def _render_sources_list(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> bool:
    await state.clear()
    context = await _access_callback(callback)
    if context is None:
        return False
    channel = context["channel"]
    async with session_factory() as session:
        rows = await repos.list_channel_sources(session, channel.id)
        others = {
            row["source"].id: await repos.count_source_channels(
                session,
                row["source"].id,
                exclude_channel_id=channel.id,
            )
            for row in rows
        }
        last_posts = await repos.get_source_last_post_times(
            session,
            [row["source"].id for row in rows],
        )
        await session.commit()

    lines = [
        "📥 <b>Источники</b>",
        _channel_hint(context),
        "",
        f"<b>Подключено: {len(rows)} из {repos.CHANNEL_SOURCE_LIMIT}</b>",
        menu_ui.format_hint(
            f"Доступ: {menu_ui.role_label(context['role'])}. "
            "Добавлять и удалять источники могут владелец и администратор."
        ),
    ]
    if not rows:
        lines.append(
            "\n<blockquote>Источников пока нет. Добавьте публичный "
            "Telegram-канал по @username.</blockquote>"
        )
    else:
        blocks = []
        for row in rows:
            source = row["source"]
            telegram_source = row["telegram_source"]
            other_count = others.get(source.id, 0)
            other_label = (
                f"да ({other_count})" if other_count else "нет"
            )
            blocks.append(
                f"<b>{html.escape(_source_title(source, telegram_source))}</b>\n"
                f"{menu_ui.format_bullet('Username', html.escape(_source_username(source, telegram_source)))}\n"
                f"{menu_ui.format_bullet('Статус', _source_status(source, telegram_source))}\n"
                f"{menu_ui.format_bullet('Последний пост', _last_post_label(source, telegram_source, context.get('timezone'), last_posts.get(source.id)))}\n"
                f"{menu_ui.format_bullet('Используется другими каналами', other_label)}"
            )
        lines.extend(["", "<blockquote>" + "\n\n".join(blocks) + "</blockquote>"])

    items = [
        (
            f"🗑 {_truncate(_source_title(row['source'], row['telegram_source']), 40)}",
            f"{kb.SOURCE_DELETE_PREFIX}{row['source'].id}",
        )
        for row in rows
    ]
    await safe_edit_text(
        callback.message,
        "\n".join(lines),
        reply_markup=kb.sources_list_keyboard(
            items,
            can_add=len(rows) < repos.CHANNEL_SOURCE_LIMIT,
        ),
        parse_mode="HTML",
    )
    return True


@router.callback_query(F.data == menu_ui.MENU_SOURCES)
async def open_sources(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    if await _render_sources_list(callback, state):
        await callback.answer()


@router.callback_query(F.data == kb.SOURCES_LIST)
async def sources_list(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    if await _render_sources_list(callback, state):
        await callback.answer()


@router.callback_query(F.data == kb.SOURCE_ADD)
async def add_source(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    context = await _access_callback(callback)
    if context is None:
        return
    async with session_factory() as session:
        rows = await repos.list_channel_sources(
            session,
            context["channel"].id,
        )
        await session.commit()
    if len(rows) >= repos.CHANNEL_SOURCE_LIMIT:
        await callback.answer(
            f"Лимит источников: {repos.CHANNEL_SOURCE_LIMIT}. "
            "Удалите один из источников.",
            show_alert=True,
        )
        return
    await state.clear()
    await state.set_state(SourceStates.waiting_username)
    await state.update_data(
        channel_id=context["channel"].id,
        client_id=context["client_id"],
    )
    await safe_edit_text(
        callback.message,
        "📥 <b>Добавить TG-канал</b>\n"
        f"{_channel_hint(context)}\n\n"
        "Пришлите @username публичного broadcast-канала.\n\n"
        + menu_ui.format_hint(
            "Бот проверит канал и покажет последние 10 постов. "
            "Вступать в канал не нужно."
        ),
        reply_markup=kb.source_add_cancel_keyboard(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(
    StateFilter(SourceStates.waiting_username),
    F.text,
    ~F.text.startswith("/"),
)
async def receive_source_username(
    message: types.Message,
    state: FSMContext,
) -> None:
    access = await _state_context(state, message.from_user, message.chat.id)
    if access is None:
        await state.clear()
        await message.answer("Сценарий устарел. Откройте «Источники» заново.")
        return
    data, context = access
    username = _normalize_username(message.text or "")
    if username is None:
        await message.answer(
            "Не понял username. Пришлите @username или ссылку t.me/username.",
        )
        return
    async with session_factory() as session:
        rows = await repos.list_channel_sources(
            session,
            context["channel"].id,
        )
        await session.commit()
    if len(rows) >= repos.CHANNEL_SOURCE_LIMIT:
        await state.clear()
        await message.answer(
            f"Лимит источников: {repos.CHANNEL_SOURCE_LIMIT}. "
            "Удалите один из источников."
        )
        return
    parser = build_telegram_preview_parser(username)
    try:
        preview = await parser.preview_channel(limit=10)
    except (TelegramSessionError, TelegramChannelError) as exc:
        await message.answer(
            f"Не удалось прочитать @{html.escape(username)}: {html.escape(str(exc))}"
        )
        return
    finally:
        await parser.close()

    title = preview.title or f"@{username}"
    lines = [
        "📥 <b>Превью источника</b>",
        f"«{html.escape(title)}»",
        f"{menu_ui.format_bullet('Username', '@' + html.escape(preview.username or username))}",
        f"{menu_ui.format_bullet('Канал', 'broadcast')}",
        "",
        f"<b>Последние посты ({len(preview.items)}):</b>",
    ]
    if preview.items:
        blocks = []
        for index, item in enumerate(preview.items[:10], start=1):
            body = item.body or item.title
            blocks.append(
                f"{index}. <b>{html.escape(item.title)}</b>\n"
                f"{html.escape(_truncate(body))}"
            )
        lines.extend(["<blockquote>" + "\n\n".join(blocks) + "</blockquote>"])
    else:
        lines.append("<blockquote>В канале не найдено текстовых постов.</blockquote>")
    await state.update_data(
        source_username=preview.username or username,
        source_title=title,
        source_tg_id=preview.tg_channel_id,
    )
    await state.set_state(SourceStates.confirming_add)
    await message.answer(
        "\n".join(lines),
        reply_markup=kb.source_add_confirm_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == kb.SOURCE_ADD_CONFIRM)
async def confirm_add_source(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    access = await _state_context(state, callback.from_user, callback.message.chat.id)
    if access is None:
        await callback.answer("Сценарий устарел", show_alert=True)
        return
    data, context = access
    username = data.get("source_username")
    title = data.get("source_title")
    tg_id = data.get("source_tg_id")
    if not username or not tg_id:
        await callback.answer("Превью устарело, повторите добавление.", show_alert=True)
        return
    try:
        async with session_factory() as session:
            source_code = f"tg_{tg_id}"
            source_id = await repos.create_source(
                session,
                code=source_code,
                display_name=title,
                kind="telegram",
                config={
                    "channel_id": tg_id,
                    "username": username,
                    "title": title,
                },
            )
            telegram_source = await repos.get_telegram_source(
                session,
                source_id,
            )
            if telegram_source is None:
                await repos.create_telegram_source(
                    session,
                    source_id=source_id,
                    tg_channel_id=int(tg_id),
                    username=username,
                    title=title,
                    created_by_client_id=context["client_id"],
                )
            await repos.subscribe_channel_to_source(
                session,
                context["channel"].id,
                source_id,
                added_by_client_id=context["client_id"],
            )
            await session.commit()
    except repos.SourceLimitExceeded:
        await callback.answer(
            f"Лимит источников: {repos.CHANNEL_SOURCE_LIMIT}.",
            show_alert=True,
        )
        return
    except Exception as exc:
        logger.exception("Не удалось добавить Telegram-источник")
        await callback.answer(
            f"Не удалось добавить источник: {exc}",
            show_alert=True,
        )
        return
    await state.clear()
    await callback.answer("Источник добавлен")
    await _render_sources_list(callback, state)


@router.callback_query(F.data == kb.SOURCE_ADD_CANCEL)
async def cancel_add_source(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await state.clear()
    await callback.answer("Добавление отменено")
    await _render_sources_list(callback, state)


@router.callback_query(
    F.data.startswith(kb.SOURCE_DELETE_PREFIX)
    & ~F.data.startswith(kb.SOURCE_DELETE_CONFIRM_PREFIX)
    & ~F.data.startswith(kb.SOURCE_DELETE_CANCEL_PREFIX)
)
async def delete_source(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    source_id = callback_int(callback.data, 2)
    context = await _access_callback(callback)
    if source_id is None or context is None:
        return
    async with session_factory() as session:
        rows = await repos.list_channel_sources(
            session,
            context["channel"].id,
        )
        source_row = next(
            (row for row in rows if row["source"].id == source_id),
            None,
        )
        other_count = await repos.count_source_channels(
            session,
            source_id,
            exclude_channel_id=context["channel"].id,
        )
        await session.commit()
    if source_row is None:
        await callback.answer("Источник не найден", show_alert=True)
        return
    source = source_row["source"]
    title = _source_title(source, source_row["telegram_source"])
    warning = (
        f"Источник используется другими каналами ({other_count}). "
        "Будет отключён только текущий канал."
        if other_count
        else "Источник будет удалён полностью."
    )
    await state.clear()
    await state.set_state(SourceStates.confirming_delete)
    await state.update_data(
        channel_id=context["channel"].id,
        client_id=context["client_id"],
        source_id=source_id,
    )
    await safe_edit_text(
        callback.message,
        f"🗑 <b>Удалить источник «{html.escape(title)}»?</b>\n\n"
        f"{html.escape(warning)}",
        reply_markup=kb.source_delete_confirm_keyboard(source_id),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data.startswith(kb.SOURCE_DELETE_CONFIRM_PREFIX))
async def confirm_delete_source(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    source_id = callback_int(callback.data, 3)
    access = await _state_context(state, callback.from_user, callback.message.chat.id)
    if source_id is None or access is None:
        await callback.answer("Сценарий устарел", show_alert=True)
        return
    _data, context = access
    async with session_factory() as session:
        removed = await repos.unsubscribe_channel_from_source(
            session,
            context["channel"].id,
            source_id,
        )
        deleted = await repos.delete_source_if_unused(session, source_id)
        await session.commit()
    await state.clear()
    await callback.answer(
        "Источник удалён" if deleted else "Источник отключён от канала",
        show_alert=True,
    )
    await _render_sources_list(callback, state)


@router.callback_query(F.data.startswith(kb.SOURCE_DELETE_CANCEL_PREFIX))
async def cancel_delete_source(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await state.clear()
    await callback.answer("Источник не удалён")
    await _render_sources_list(callback, state)


__all__ = ["router"]

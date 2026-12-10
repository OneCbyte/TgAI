import logging

from aiogram import Bot, F, Router, types
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext

from bot import (
    channel_sync,
    handlers_connect,
    handlers_content,
    handlers_new_post,
    handlers_prompts,
    handlers_queue,
    handlers_settings,
)
from bot import menu as menu_ui
from bot.deps import get_arq, session_factory
from bot.ui import safe_edit_text
from db import repos
from db.session import utcnow


logger = logging.getLogger(__name__)
router = Router()


class _MenuMessage:
    """Message-like proxy: menu actions edit the current menu message."""

    def __init__(self, callback: types.CallbackQuery) -> None:
        self._callback = callback
        self.from_user = callback.from_user
        self.chat = callback.message.chat
        self.text = ""

    async def answer(self, text: str, **kwargs) -> None:
        await safe_edit_text(self._callback.message, text, **kwargs)


async def _context(callback: types.CallbackQuery) -> dict:
    async with session_factory() as session:
        context = await menu_ui.load_menu_context(
            session,
            callback.from_user,
            callback.message.chat.id,
        )
        await session.commit()
    return context


async def _edit_menu(
    callback: types.CallbackQuery,
    text: str,
    keyboard=None,
) -> None:
    try:
        await safe_edit_text(
            callback.message,
            text,
            reply_markup=keyboard,
            parse_mode="HTML",
        )
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
        await callback.message.answer(
            text,
            reply_markup=keyboard,
            parse_mode="HTML",
        )


async def _render_main(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await state.clear()
    context = await _context(callback)
    await _edit_menu(
        callback,
        menu_ui.main_menu_text(context, callback.from_user),
        menu_ui.main_menu_keyboard(context),
    )


async def _render_cabinet(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await state.clear()
    context = await _context(callback)
    await _edit_menu(
        callback,
        menu_ui.cabinet_text(context, callback.from_user),
        menu_ui.cabinet_keyboard(context),
    )


async def _render_settings(
    callback: types.CallbackQuery,
    state: FSMContext,
    page: int = 1,
) -> bool:
    await state.clear()
    context = await _context(callback)
    if context["channel"] is None:
        await callback.answer(
            "Сначала подключите канал",
            show_alert=True,
        )
        await _render_main(callback, state)
        return False
    if context["role"] != "owner":
        await callback.answer(
            "Настройки доступны только владельцу канала",
            show_alert=True,
        )
        await _render_cabinet(callback, state)
        return False
    await _edit_menu(
        callback,
        menu_ui.settings_text(context, page),
        menu_ui.settings_keyboard(context, page),
    )
    return True


async def _render_channel(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> bool:
    await state.clear()
    context = await _context(callback)
    if context["channel"] is None:
        await callback.answer(
            "Сначала подключите канал",
            show_alert=True,
        )
        await _render_main(callback, state)
        return False
    await _edit_menu(
        callback,
        menu_ui.channel_text(context),
        menu_ui.channel_keyboard(context),
    )
    return True


async def _render_content_style(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> bool:
    await state.clear()
    context = await _context(callback)
    if context["channel"] is None:
        await callback.answer("Сначала подключите канал", show_alert=True)
        await _render_main(callback, state)
        return False
    if context["role"] != "owner":
        await callback.answer(
            "Контент и стиль доступны только владельцу канала",
            show_alert=True,
        )
        return False
    await _edit_menu(
        callback,
        menu_ui.content_style_text(context),
        menu_ui.content_style_keyboard(context),
    )
    return True


async def _render_mode_schedule(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> bool:
    return await handlers_settings.show_mode_schedule(callback, state)


async def _render_channels_people(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await state.clear()
    context = await _context(callback)
    await _edit_menu(
        callback,
        menu_ui.channels_people_text(context, callback.from_user),
        menu_ui.channels_people_keyboard(context),
    )


@router.callback_query(F.data == menu_ui.MENU_MAIN)
async def open_main(
    callback: types.CallbackQuery,
    state: FSMContext,
    bot: Bot | None = None,
) -> None:
    if bot is not None:
        await channel_sync.sync_active_channel_identity(
            bot,
            callback.from_user,
            callback.message.chat.id,
        )
    await _render_main(callback, state)
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_CONTENT_STYLE)
async def open_content_style(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await _render_content_style(callback, state)
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_MODE_SCHEDULE)
async def open_mode_schedule(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    if await _render_mode_schedule(callback, state):
        await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_CHANNELS_PEOPLE)
async def open_channels_people(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await _render_channels_people(callback, state)
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_TOGGLE_PAUSE)
async def toggle_pause(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    context = await _context(callback)
    channel = context["channel"]
    if channel is None:
        await callback.answer("Сначала подключите канал", show_alert=True)
        return
    if context["role"] not in ("owner", "admin"):
        await callback.answer("Нет доступа к каналу", show_alert=True)
        return

    settings = context["settings"]
    current = settings.sleep_enabled if settings is not None else 0
    sleep_enabled = 0 if current else 1
    async with session_factory() as session:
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

    await callback.answer(
        "⏸ Генерация на паузе"
        if sleep_enabled
        else "▶️ Генерация возобновлена"
    )
    await _render_main(callback, state)


@router.callback_query(F.data == menu_ui.MENU_GENERATE_NOW)
async def generate_now(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    context = await _context(callback)
    channel = context["channel"]
    if channel is None:
        await callback.answer(
            "Сначала подключите канал",
            show_alert=True,
        )
        return
    if context["waiting"] <= 0:
        await callback.answer(
            "Нет свежих новостей для генерации",
            show_alert=True,
        )
        return
    if context["pending"] >= context["drafts_limit"]:
        await callback.answer(
            "Очередь черновиков заполнена",
            show_alert=True,
        )
        return

    try:
        arq = await get_arq()
        await arq.enqueue_job(
            "generate_now",
            channel.id,
            callback.message.chat.id,
        )
    except Exception:
        logger.exception(
            "Не удалось поставить приоритетную генерацию channel=%s",
            channel.id,
        )
        await callback.answer(
            "Не удалось запустить генерацию",
            show_alert=True,
        )
        return

    await callback.answer("⚡ Генерация запущена")
    await _render_main(callback, state)


@router.callback_query(F.data == menu_ui.MENU_CLEAR_QUEUE)
async def clear_queue(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    context = await _context(callback)
    channel = context["channel"]
    if channel is None:
        await callback.answer(
            "Сначала подключите канал",
            show_alert=True,
        )
        return
    if context["role"] not in ("owner", "admin"):
        await callback.answer(
            "Нет доступа к каналу",
            show_alert=True,
        )
        return

    channel_label = channel.title or channel.username or str(channel.id)
    ok, cleared, text = await handlers_queue.clear_queue_for_channel(
        channel.id,
        channel_label,
    )
    if not ok:
        await callback.answer(text, show_alert=True)
        return
    await callback.answer(
        text,
        show_alert=cleared == 0,
    )
    await state.clear()
    await handlers_connect.cmd_status(_MenuMessage(callback))


@router.callback_query(F.data == menu_ui.MENU_CABINET)
async def open_cabinet(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await _render_cabinet(callback, state)
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_SETTINGS)
async def open_settings(
    callback: types.CallbackQuery,
    state: FSMContext,
    bot: Bot | None = None,
) -> None:
    if bot is not None:
        await channel_sync.sync_active_channel_identity(
            bot,
            callback.from_user,
            callback.message.chat.id,
        )
    await _render_content_style(callback, state)
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_SETTINGS_PAGE_1)
async def open_settings_page_1(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await _render_content_style(callback, state)
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_SETTINGS_PAGE_2)
async def open_settings_page_2(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await _render_content_style(callback, state)
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_CHANNEL)
async def open_channel(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await _render_channel(callback, state)
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_CABINET_CONNECT)
async def cabinet_connect(
    callback: types.CallbackQuery,
    state: FSMContext,
    bot: Bot,
) -> None:
    await state.clear()
    await handlers_connect.cmd_connect(
        _MenuMessage(callback),
        state,
        bot,
    )
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_CABINET_LIST)
async def cabinet_list(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await state.clear()
    await handlers_connect.cmd_list(_MenuMessage(callback))
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_CABINET_MEMBERS)
async def cabinet_members(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await state.clear()
    await handlers_connect.cmd_members(_MenuMessage(callback))
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_CABINET_NOTIFICATIONS)
async def cabinet_notifications(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await state.clear()
    await handlers_connect.cmd_notifications(_MenuMessage(callback))
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_CABINET_INVITE)
async def cabinet_invite(
    callback: types.CallbackQuery,
    state: FSMContext,
    bot: Bot,
) -> None:
    await state.clear()
    await handlers_connect.cmd_invite(_MenuMessage(callback), bot)
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_CHANNEL_UNLINK)
async def channel_unlink(
    callback: types.CallbackQuery,
    state: FSMContext,
    bot: Bot,
) -> None:
    await handlers_connect.cmd_unlink(
        _MenuMessage(callback),
        state,
        bot=bot,
    )
    await callback.answer()


async def _section_context(callback: types.CallbackQuery) -> dict | None:
    context = await _context(callback)
    if context["channel"] is None:
        await callback.answer("Сначала подключите канал", show_alert=True)
        return None
    if context["role"] != "owner":
        await callback.answer(
            "Настройки доступны только владельцу канала",
            show_alert=True,
        )
        return None
    return context


@router.callback_query(F.data == menu_ui.MENU_SETTINGS_TOPICS)
async def settings_topics(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    context = await _section_context(callback)
    if context is None:
        return
    await state.clear()
    await handlers_settings.open_topics(
        _MenuMessage(callback),
        state,
        context,
    )
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_SETTINGS_WIZARD)
async def settings_wizard_legacy(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await settings_schedule(callback, state)


@router.callback_query(F.data == menu_ui.MENU_SETTINGS_SCHEDULE)
async def settings_schedule(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    if await _render_mode_schedule(callback, state):
        await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_SETTINGS_LINKS)
async def settings_links(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    context = await _section_context(callback)
    if context is None:
        return
    await state.clear()
    await handlers_settings.open_links(
        _MenuMessage(callback),
        state,
        context,
    )
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_SETTINGS_PUBLICATION)
async def settings_publication(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    context = await _section_context(callback)
    if context is None:
        return
    await state.clear()
    await handlers_settings.open_publication(
        _MenuMessage(callback),
        state,
        context,
    )
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_SETTINGS_LENGTH)
async def settings_length(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await handlers_content.cmd_length(_MenuMessage(callback), state)
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_SETTINGS_STYLE)
async def settings_structure(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await handlers_prompts.cmd_structure(_MenuMessage(callback), state)
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_SETTINGS_PERSONA)
async def settings_persona(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await handlers_prompts.cmd_persona(_MenuMessage(callback), state)
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_SETTINGS_EMOTIONS)
async def settings_emotions(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await handlers_prompts.cmd_emotions(_MenuMessage(callback), state)
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_SETTINGS_PROMPT)
async def settings_prompt(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    context = await _context(callback)
    if context["channel"] is None:
        await callback.answer("Сначала подключите канал", show_alert=True)
        return
    if context["role"] != "owner":
        await callback.answer(
            "Настройки доступны только владельцу канала",
            show_alert=True,
        )
        return

    await state.clear()
    await handlers_prompts.show_system_prompt(
        _MenuMessage(callback),
        context["channel"],
        context["prompt_selection"],
        context["settings"],
    )
    await callback.answer()


async def _toggle_sleep(
    callback: types.CallbackQuery,
    context: dict,
) -> None:
    channel = context["channel"]
    settings = context["settings"]
    current = settings.sleep_enabled if settings is not None else 0
    sleep_enabled = 0 if current else 1
    async with session_factory() as session:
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

    await callback.answer(
        "Режим сна включён" if sleep_enabled else "Режим сна выключен"
    )


@router.callback_query(F.data == menu_ui.MENU_SETTINGS_SLEEP)
async def settings_sleep(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    context = await _context(callback)
    if context["channel"] is None:
        await callback.answer("Сначала подключите канал", show_alert=True)
        return
    if context["role"] != "owner":
        await callback.answer(
            "Настройки доступны только владельцу канала",
            show_alert=True,
        )
        return

    await _toggle_sleep(callback, context)
    await _render_settings(callback, state)


@router.callback_query(F.data == menu_ui.MENU_CHANNEL_SLEEP)
async def channel_sleep(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    context = await _context(callback)
    if context["channel"] is None:
        await callback.answer("Сначала подключите канал", show_alert=True)
        return
    if context["role"] not in ("owner", "admin"):
        await callback.answer(
            "Нет доступа к настройкам канала",
            show_alert=True,
        )
        return

    await _toggle_sleep(callback, context)
    await _render_channel(callback, state)


@router.callback_query(F.data == menu_ui.MENU_CHANNEL_NEW_POST)
async def channel_new_post(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await handlers_new_post.cmd_new_post(_MenuMessage(callback), state)
    await callback.answer()


@router.callback_query(F.data == menu_ui.MENU_CHANNEL_STATUS)
async def channel_status(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await state.clear()
    await handlers_connect.cmd_status(_MenuMessage(callback))
    await callback.answer()


__all__ = ["router"]

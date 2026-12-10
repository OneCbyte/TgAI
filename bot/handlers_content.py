import html

from aiogram import F, Router, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext

from bot import menu as menu_ui
from bot.content_common import active_owner_channel, channel_label
from bot.deps import session_factory
from bot.keyboards import length_keyboard, menu_back_keyboard
from bot.states import ContentStates
from bot.ui import safe_edit_text
from db import repos


router = Router()

LENGTH_MIN = 200
LENGTH_MAX = 4000


async def _menu(user, chat_id, kind: str = "length"):
    async with session_factory() as session:
        channel, error = await active_owner_channel(session, user, chat_id)
        if error:
            await session.commit()
            return error, None
        settings = await repos.get_channel_settings(session, channel.id)
        await session.commit()

    label = html.escape(channel_label(channel))
    post_length = settings.post_length if settings else "medium"
    post_length_custom = settings.post_length_custom if settings else None
    text = (
        "📏 <b>Длина поста</b>\n"
        f"{menu_ui.format_hint('«' + label + '»')}\n\n"
        f"{menu_ui.format_bullet('Сейчас', menu_ui.post_length_label(settings))}\n\n"
        f"{menu_ui.format_hint('До 1024 символов с картинкой — подпись к фото. Больше — текст отдельным сообщением, затем фото. Без картинки — до 4000.')}"
    )
    return (
        text,
        length_keyboard(
            post_length,
            post_length_custom is not None,
            back_callback=menu_ui.MENU_CONTENT_STYLE,
        ),
    )


async def _save(callback, **kwargs) -> bool:
    async with session_factory() as session:
        channel, error = await active_owner_channel(
            session, callback.from_user, callback.message.chat.id
        )
        if error:
            await session.commit()
            await callback.answer(error, show_alert=True)
            return False
        await repos.save_settings(session, channel.id, **kwargs)
        await session.commit()
    return True


async def _refresh(callback, kind: str = "length") -> None:
    text, keyboard = await _menu(
        callback.from_user, callback.message.chat.id, kind
    )
    await safe_edit_text(callback.message, 
        text,
        reply_markup=keyboard,
        parse_mode="HTML",
    )


@router.message(Command("length"))
async def cmd_length(message: types.Message, state: FSMContext) -> None:
    await state.clear()
    text, keyboard = await _menu(message.from_user, message.chat.id)
    await message.answer(text, reply_markup=keyboard, parse_mode="HTML")


@router.callback_query(F.data.startswith("length:set:"))
async def set_length(callback: types.CallbackQuery, state: FSMContext) -> None:
    try:
        value = callback.data.split(":")[2]
    except IndexError:
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
    if value not in {"short", "medium", "long", "custom"}:
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
    if value == "custom":
        await state.set_state(ContentStates.waiting_length_custom)
        await callback.message.answer(
            f"Пришли длину поста в символах ({LENGTH_MIN}–{LENGTH_MAX}):",
            reply_markup=menu_back_keyboard("menu:settings:length"),
        )
        await callback.answer()
        return
    if await _save(callback, post_length=value):
        await _refresh(callback)
        await callback.answer("Сохранено")


@router.callback_query(F.data == "length:delete_custom")
async def delete_length_custom(callback: types.CallbackQuery) -> None:
    if await _save(
        callback,
        post_length="medium",
        clear_post_length_custom=True,
    ):
        await _refresh(callback)
        await callback.answer("Свой размер удалён")


@router.message(ContentStates.waiting_length_custom)
async def receive_length_custom(
    message: types.Message,
    state: FSMContext,
) -> None:
    text = (message.text or "").strip()
    if not text.isdigit() or not LENGTH_MIN <= int(text) <= LENGTH_MAX:
        await message.answer(
            f"Нужно число от {LENGTH_MIN} до {LENGTH_MAX}.",
            reply_markup=menu_back_keyboard("menu:settings:length"),
        )
        return

    async with session_factory() as session:
        channel, error = await active_owner_channel(
            session, message.from_user, message.chat.id
        )
        if error:
            await session.commit()
            await state.clear()
            await message.answer(error)
            return
        await repos.save_settings(
            session,
            channel.id,
            post_length="custom",
            post_length_custom=int(text),
        )
        await session.commit()

    await state.clear()
    await message.answer(f"Сохранено: длина поста {text} символов.")


__all__ = ["router"]

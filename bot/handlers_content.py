from aiogram import F, Router, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext

from bot.deps import session_factory
from bot.keyboards import emotion_keyboard, length_keyboard, style_keyboard
from bot.states import ContentStates
from db import repos


router = Router()

LENGTH_MIN = 200
LENGTH_MAX = 4000
PROMPT_MAX = 2000


async def _active_owner_channel(session, user, chat_id):
    client_id = await repos.upsert_client(
        session,
        tg_user_id=user.id,
        tg_chat_id=chat_id,
        username=user.username,
        first_name=user.first_name,
    )
    channel = await repos.resolve_active_channel(session, client_id)
    if channel is None:
        return None, "Сначала подключи канал: /connect"
    try:
        await repos.require_role(session, client_id, channel.id, roles=("owner",))
    except repos.AccessDenied:
        label = channel.title or channel.username or str(channel.id)
        return None, f"Канал «{label}»: изменять может только владелец."
    return channel, None


def _channel_label(channel) -> str:
    return channel.title or channel.username or str(channel.id)


async def _menu(user, chat_id, kind: str):
    async with session_factory() as session:
        channel, error = await _active_owner_channel(session, user, chat_id)
        if error:
            await session.commit()
            return error, None
        settings = await repos.get_channel_settings(session, channel.id)
        await session.commit()

    label = _channel_label(channel)
    post_length = settings.post_length if settings else "medium"
    post_length_custom = settings.post_length_custom if settings else None
    post_style = settings.post_style if settings else "news"
    post_style_prompt = settings.post_style_prompt if settings else None
    post_emotion = settings.post_emotion if settings else "neutral"
    post_emotion_prompt = settings.post_emotion_prompt if settings else None

    if kind == "length":
        suffix = ""
        if post_length == "custom" and post_length_custom:
            suffix = f" ({post_length_custom} символов)"
        return (
            f"Канал «{label}»: длина поста — {post_length}{suffix}.",
            length_keyboard(post_length, post_length_custom is not None),
        )
    if kind == "style":
        return (
            f"Канал «{label}»: оформление — {post_style}.",
            style_keyboard(post_style, post_style_prompt is not None),
        )
    return (
        f"Канал «{label}»: эмоциональный тон — {post_emotion}.",
        emotion_keyboard(post_emotion, post_emotion_prompt is not None),
    )


async def _save(callback, **kwargs) -> bool:
    async with session_factory() as session:
        channel, error = await _active_owner_channel(
            session, callback.from_user, callback.message.chat.id
        )
        if error:
            await session.commit()
            await callback.answer(error, show_alert=True)
            return False
        await repos.save_settings(session, channel.id, **kwargs)
        await session.commit()
    return True


async def _refresh(callback, kind: str) -> None:
    text, keyboard = await _menu(
        callback.from_user, callback.message.chat.id, kind
    )
    await callback.message.edit_text(text, reply_markup=keyboard)


@router.message(Command("length"))
async def cmd_length(message: types.Message, state: FSMContext) -> None:
    await state.clear()
    text, keyboard = await _menu(message.from_user, message.chat.id, "length")
    await message.answer(text, reply_markup=keyboard)


@router.message(Command("style"))
async def cmd_style(message: types.Message, state: FSMContext) -> None:
    await state.clear()
    text, keyboard = await _menu(message.from_user, message.chat.id, "style")
    await message.answer(text, reply_markup=keyboard)


@router.message(Command("emotions"))
async def cmd_emotions(message: types.Message, state: FSMContext) -> None:
    await state.clear()
    text, keyboard = await _menu(message.from_user, message.chat.id, "emotion")
    await message.answer(text, reply_markup=keyboard)


@router.callback_query(F.data.startswith("length:set:"))
async def set_length(callback: types.CallbackQuery, state: FSMContext) -> None:
    value = callback.data.split(":")[2]
    if value == "custom":
        await state.set_state(ContentStates.waiting_length_custom)
        await callback.message.answer(
            f"Пришли длину поста в символах ({LENGTH_MIN}–{LENGTH_MAX}):"
        )
        await callback.answer()
        return
    if await _save(callback, post_length=value):
        await _refresh(callback, "length")
        await callback.answer("Сохранено")


@router.callback_query(F.data == "length:delete_custom")
async def delete_length_custom(callback: types.CallbackQuery) -> None:
    if await _save(
        callback,
        post_length="medium",
        clear_post_length_custom=True,
    ):
        await _refresh(callback, "length")
        await callback.answer("Свой размер удалён")


@router.callback_query(F.data.startswith("style:set:"))
async def set_style(callback: types.CallbackQuery, state: FSMContext) -> None:
    value = callback.data.split(":")[2]
    if value == "custom":
        await state.set_state(ContentStates.waiting_style_prompt)
        await callback.message.answer(
            "Пришли system-промпт для оформления поста "
            f"(до {PROMPT_MAX} символов):"
        )
        await callback.answer()
        return
    if await _save(callback, post_style=value):
        await _refresh(callback, "style")
        await callback.answer("Сохранено")


@router.callback_query(F.data == "style:delete_custom")
async def delete_style_custom(callback: types.CallbackQuery) -> None:
    if await _save(
        callback,
        post_style="news",
        clear_post_style_prompt=True,
    ):
        await _refresh(callback, "style")
        await callback.answer("Свой стиль удалён")


@router.callback_query(F.data.startswith("emotion:set:"))
async def set_emotion(callback: types.CallbackQuery, state: FSMContext) -> None:
    value = callback.data.split(":")[2]
    if value == "custom":
        await state.set_state(ContentStates.waiting_emotion_prompt)
        await callback.message.answer(
            "Пришли system-промпт для эмоционального тона "
            f"(до {PROMPT_MAX} символов):"
        )
        await callback.answer()
        return
    if await _save(callback, post_emotion=value):
        await _refresh(callback, "emotion")
        await callback.answer("Сохранено")


@router.callback_query(F.data == "emotion:delete_custom")
async def delete_emotion_custom(callback: types.CallbackQuery) -> None:
    if await _save(
        callback,
        post_emotion="neutral",
        clear_post_emotion_prompt=True,
    ):
        await _refresh(callback, "emotion")
        await callback.answer("Свой тон удалён")


@router.message(ContentStates.waiting_length_custom)
async def receive_length_custom(
    message: types.Message,
    state: FSMContext,
) -> None:
    text = (message.text or "").strip()
    if not text.isdigit() or not LENGTH_MIN <= int(text) <= LENGTH_MAX:
        await message.answer(f"Нужно число от {LENGTH_MIN} до {LENGTH_MAX}.")
        return

    async with session_factory() as session:
        channel, error = await _active_owner_channel(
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


@router.message(ContentStates.waiting_style_prompt)
async def receive_style_prompt(
    message: types.Message,
    state: FSMContext,
) -> None:
    text = (message.text or "").strip()
    if not text or len(text) > PROMPT_MAX:
        await message.answer(f"Пришли текст от 1 до {PROMPT_MAX} символов.")
        return

    async with session_factory() as session:
        channel, error = await _active_owner_channel(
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
            post_style="custom",
            post_style_prompt=text,
        )
        await session.commit()

    await state.clear()
    await message.answer("Свой стиль сохранён.")


@router.message(ContentStates.waiting_emotion_prompt)
async def receive_emotion_prompt(
    message: types.Message,
    state: FSMContext,
) -> None:
    text = (message.text or "").strip()
    if not text or len(text) > PROMPT_MAX:
        await message.answer(f"Пришли текст от 1 до {PROMPT_MAX} символов.")
        return

    async with session_factory() as session:
        channel, error = await _active_owner_channel(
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
            post_emotion="custom",
            post_emotion_prompt=text,
        )
        await session.commit()

    await state.clear()
    await message.answer("Свой тон сохранён.")


__all__ = ["router"]

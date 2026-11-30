import html

from aiogram import F, Router, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext

from bot.content_common import active_owner_channel, channel_label
from bot.deps import session_factory
from bot.keyboards import exit_keyboard, prompt_blocks_keyboard
from bot.render import trim_plain, utf16_len
from bot.states import ContentStates
from db import repos
from gen.generate import (
    PromptBuildError,
    build_system_prompt,
    load_prompt,
    resolve_max_chars,
)


router = Router()

PROMPT_MAX = 2000
TITLE_MAX = 64
PERSONA_TITLE_MAX = 32
KIND_LABELS = {
    "style": "оформление",
    "persona": "стиль речи",
    "emotion": "эмоциональный тон",
}
KIND_HEADERS = {
    "style": ("🎨", "Оформление"),
    "persona": ("🗣", "Стиль речи"),
    "emotion": ("🎭", "Эмоциональный тон"),
}


def _title_max(kind: str) -> int:
    return PERSONA_TITLE_MAX if kind == "persona" else TITLE_MAX


def _escape(value: str | None) -> str:
    return html.escape(value or "")


async def _menu(user, chat_id, kind: str):
    async with session_factory() as session:
        channel, error = await active_owner_channel(session, user, chat_id)
        if error:
            await session.commit()
            return _escape(error), None
        selection = await repos.get_channel_prompt_selection(
            session,
            channel.id,
        )
        blocks = await repos.list_prompt_blocks(session, kind, channel.id)
        await session.commit()

    selected = selection[kind]
    selected_title = "не выбран"
    if selected is not None:
        selected_title = _escape(selected.title)
    emoji, header = KIND_HEADERS[kind]
    text = (
        f"{emoji} <b>{header}</b>\n"
        f"<i>«{_escape(channel_label(channel))}»</i>\n\n"
        f"• <b>Сейчас:</b> {selected_title}"
    )
    if selected is not None and not selected.is_system:
        text += f"\n\n<blockquote>{_escape(selected.body)}</blockquote>"
    text += (
        "\n\n<i>Выберите блок ниже или создайте свой.</i>"
    )
    return text, prompt_blocks_keyboard(kind, blocks, selected)


async def _refresh(callback: types.CallbackQuery, kind: str) -> None:
    text, keyboard = await _menu(
        callback.from_user,
        callback.message.chat.id,
        kind,
    )
    await callback.message.edit_text(
        text,
        reply_markup=keyboard,
        parse_mode="HTML",
    )


async def _send_menu(message: types.Message, kind: str) -> None:
    text, keyboard = await _menu(
        message.from_user,
        message.chat.id,
        kind,
    )
    await message.answer(text, reply_markup=keyboard, parse_mode="HTML")


async def _callback_channel(callback: types.CallbackQuery):
    async with session_factory() as session:
        channel, error = await active_owner_channel(
            session,
            callback.from_user,
            callback.message.chat.id,
        )
        if error:
            await session.commit()
            await callback.answer(_escape(error), show_alert=True)
            return None
        await session.commit()
        return channel


@router.message(Command("style"))
async def cmd_style(message: types.Message, state: FSMContext) -> None:
    await state.clear()
    await _send_menu(message, "style")


@router.message(Command("persona"))
async def cmd_persona(message: types.Message, state: FSMContext) -> None:
    await state.clear()
    await _send_menu(message, "persona")


@router.message(Command("emotions"))
async def cmd_emotions(message: types.Message, state: FSMContext) -> None:
    await state.clear()
    await _send_menu(message, "emotion")


@router.callback_query(F.data.startswith("pblock:"))
async def handle_prompt_block(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    parts = callback.data.split(":", 2)
    if len(parts) != 3 or parts[1] not in KIND_LABELS:
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
    kind = parts[1]
    action = parts[2]
    channel = await _callback_channel(callback)
    if channel is None:
        return

    if action == "new":
        await state.set_state(ContentStates.waiting_block_title)
        await state.update_data(
            block_kind=kind,
            block_channel_id=channel.id,
        )
        await callback.message.answer(
            "Пришли название своего варианта "
            f"(до {_title_max(kind)} символов):",
            reply_markup=exit_keyboard(),
        )
        await callback.answer()
        return

    if action == "preview":
        await _send_preview(callback, channel.id)
        return

    if action == "delete":
        await _delete_custom(callback, channel.id, kind)
        return

    if not action.isdigit():
        await callback.answer("Некорректная кнопка", show_alert=True)
        return

    async with session_factory() as session:
        try:
            await repos.set_channel_prompt_block(
                session,
                channel.id,
                kind,
                int(action),
            )
        except ValueError:
            await session.rollback()
            await callback.answer(
                "Этот блок недоступен для канала",
                show_alert=True,
            )
            return
        await session.commit()

    await _refresh(callback, kind)
    await callback.answer("Сохранено")


async def _delete_custom(
    callback: types.CallbackQuery,
    channel_id: int,
    kind: str,
) -> None:
    async with session_factory() as session:
        selection = await repos.get_channel_prompt_selection(
            session,
            channel_id,
        )
        selected = selection[kind]
        if selected is None or selected.is_system:
            await session.rollback()
            await callback.answer("Удалять можно только свой блок", show_alert=True)
            return
        await repos.deactivate_prompt_block(session, selected.id)
        default_id = None
        if kind == "style":
            default = await repos.get_prompt_block_by_code(
                session,
                "style",
                "news",
            )
            default_id = default.id if default is not None else None
            await repos.save_settings(
                session,
                channel_id,
                post_style="news",
                clear_post_style_prompt=True,
            )
        elif kind == "emotion":
            await repos.save_settings(
                session,
                channel_id,
                post_emotion="neutral",
                clear_post_emotion_prompt=True,
            )
        await repos.set_channel_prompt_block(
            session,
            channel_id,
            kind,
            default_id,
        )
        await session.commit()

    await _refresh(callback, kind)
    await callback.answer("Свой блок удалён")


@router.message(ContentStates.waiting_block_title)
async def receive_block_title(
    message: types.Message,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    kind = data.get("block_kind")
    title_max = _title_max(kind)
    title = (message.text or "").strip()
    if not title or len(title) > title_max:
        await message.answer(
            f"Нужно название от 1 до {title_max} символов.",
            reply_markup=exit_keyboard(),
        )
        return
    await state.update_data(block_title=title)
    await state.set_state(ContentStates.waiting_block_body)
    await message.answer(
        "Теперь пришли текст промпта "
        f"(до {PROMPT_MAX} символов):",
        reply_markup=exit_keyboard(),
    )


@router.message(ContentStates.waiting_block_body)
async def receive_block_body(
    message: types.Message,
    state: FSMContext,
) -> None:
    body = (message.text or "").strip()
    if not body or len(body) > PROMPT_MAX:
        await message.answer(
            f"Нужен текст от 1 до {PROMPT_MAX} символов.",
            reply_markup=exit_keyboard(),
        )
        return

    data = await state.get_data()
    kind = data.get("block_kind")
    title = data.get("block_title")
    if kind not in KIND_LABELS or not title:
        await state.clear()
        await message.answer("Сценарий устарел. Запусти /style, /persona или /emotions заново.")
        return

    async with session_factory() as session:
        channel, error = await active_owner_channel(
            session,
            message.from_user,
            message.chat.id,
        )
        if error:
            await session.commit()
            await state.clear()
            await message.answer(error)
            return
        expected_channel_id = data.get("block_channel_id")
        if expected_channel_id is not None and expected_channel_id != channel.id:
            await session.rollback()
            await state.clear()
            await message.answer(
                "Активный канал изменился. Запусти /style, /persona или /emotions заново."
            )
            return
        client_id = await repos.upsert_client(
            session,
            tg_user_id=message.from_user.id,
            tg_chat_id=message.chat.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        block_id = await repos.create_custom_prompt_block(
            session,
            channel_id=channel.id,
            kind=kind,
            title=title,
            body=body,
            created_by_client_id=client_id,
        )
        await repos.set_channel_prompt_block(
            session,
            channel.id,
            kind,
            block_id,
        )
        await session.commit()

    await state.clear()
    await message.answer("Свой блок сохранён и выбран.")
    await _send_menu(message, kind)


async def _send_preview(
    callback: types.CallbackQuery,
    channel_id: int,
) -> None:
    async with session_factory() as session:
        selection = await repos.get_channel_prompt_selection(
            session,
            channel_id,
        )
        settings = selection["settings"]
        await session.commit()

    style_block = selection["style"]
    persona_block = selection["persona"]
    emotion_block = selection["emotion"]
    max_chars = resolve_max_chars(
        settings.post_length if settings else "medium",
        settings.post_length_custom if settings else None,
    )
    base = load_prompt("generate_post_v1").get("system", "")
    try:
        system_prompt = build_system_prompt(
            base,
            post_style="custom" if style_block is not None
            else (settings.post_style if settings else "news"),
            post_style_prompt=(
                style_block.body if style_block is not None
                else (settings.post_style_prompt if settings else None)
            ),
            post_persona_prompt=(
                persona_block.body if persona_block is not None else None
            ),
            post_emotion="custom" if emotion_block is not None
            else (settings.post_emotion if settings else "neutral"),
            post_emotion_prompt=(
                emotion_block.body if emotion_block is not None
                else (settings.post_emotion_prompt if settings else None)
            ),
            max_chars=max_chars,
        )
    except PromptBuildError as exc:
        await callback.answer(str(exc), show_alert=True)
        return

    text = (
        f"🧩 System prompt ({utf16_len(system_prompt)} символов)\n\n"
        + trim_plain(system_prompt, 3900)
    )
    await callback.message.answer(text)
    await callback.answer()


__all__ = ["router"]

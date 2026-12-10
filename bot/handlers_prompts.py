import html

from aiogram import F, Router, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext

from bot import menu as menu_ui
from bot.content_common import active_owner_channel, channel_label
from bot.deps import session_factory
from bot.keyboards import menu_back_keyboard, prompt_blocks_keyboard
from bot.render import utf16_len
from bot.states import ContentStates
from bot.ui import safe_edit_text
from db import repos
from gen.generate import resolve_max_chars


router = Router()

PROMPT_MAX = 2000
TITLE_MAX = 64
PERSONA_TITLE_MAX = 32
PREVIEW_LIMIT = 3800
KIND_LABELS = {
    "style": "структура",
    "persona": "стиль речи",
    "emotion": "эмоциональный тон",
}
KIND_HEADERS = {
    "style": ("🎨", "Структура"),
    "persona": ("🗣", "Стиль речи"),
    "emotion": ("🎭", "Эмоциональный тон"),
}
CUSTOM_PROMPT_HINTS = {
    "style": (
        "Опишите структуру поста: сколько абзацев, что должно быть "
        "в первом, нужна ли авторская реакция в конце, допустимы ли "
        "списки и эмодзи. Опирайтесь на факты источников и не "
        "добавляйте служебные заголовки."
    ),
    "persona": (
        "Опишите, кто говорит: роль, лексику, обращение к читателю, "
        "чего избегать. Персона меняет манеру речи, но не факты "
        "и не выводы."
    ),
    "emotion": (
        "Опишите эмоциональный тон: интенсивность, допустимые эмоции, "
        "слова и знаки, которые нужно избегать. Эмоция окрашивает "
        "текст, но не меняет факты."
    ),
}


def _title_max(kind: str) -> int:
    return PERSONA_TITLE_MAX if kind == "persona" else TITLE_MAX


def _escape(value: str | None) -> str:
    return html.escape(value or "")


def _block_back_callback(kind: str | None) -> str:
    return menu_ui.MENU_CONTENT_STYLE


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
    return text, prompt_blocks_keyboard(
        kind,
        blocks,
        selected,
        back_callback=menu_ui.MENU_CONTENT_STYLE,
    )


async def _refresh(callback: types.CallbackQuery, kind: str) -> None:
    text, keyboard = await _menu(
        callback.from_user,
        callback.message.chat.id,
        kind,
    )
    await safe_edit_text(callback.message, 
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


@router.message(Command("structure", "style"))
async def cmd_structure(message: types.Message, state: FSMContext) -> None:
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
            reply_markup=menu_back_keyboard(_block_back_callback(kind)),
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
            reply_markup=menu_back_keyboard(_block_back_callback(kind)),
        )
        return
    await state.update_data(block_title=title)
    await state.set_state(ContentStates.waiting_block_body)
    hint = CUSTOM_PROMPT_HINTS.get(kind)
    text = ""
    if hint is not None:
        text += f"<blockquote>{hint}</blockquote>\n\n"
    text += (
        "Напишите ваш промпт "
        f"(до {PROMPT_MAX} символов):"
    )
    await message.answer(
        text,
        reply_markup=menu_back_keyboard(_block_back_callback(kind)),
        parse_mode="HTML",
    )


@router.message(ContentStates.waiting_block_body)
async def receive_block_body(
    message: types.Message,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    kind = data.get("block_kind")
    body = (message.text or "").strip()
    if not body or len(body) > PROMPT_MAX:
        await message.answer(
            f"Нужен текст от 1 до {PROMPT_MAX} символов.",
            reply_markup=menu_back_keyboard(_block_back_callback(kind)),
        )
        return

    title = data.get("block_title")
    if kind not in KIND_LABELS or not title:
        await state.clear()
        await message.answer(
            "Сценарий устарел. Запусти /structure, /persona "
            "или /emotions заново."
        )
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
                "Активный канал изменился. Запусти /structure, /persona "
                "или /emotions заново."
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


def _preview_sections(selection: dict) -> list[tuple[str, str, str, str]]:
    sections: list[tuple[str, str, str, str]] = []

    style_block = selection["style"]
    if style_block is not None and not style_block.is_system:
        sections.append(
            ("🎨", "Структура", style_block.title, style_block.body)
        )

    persona_block = selection["persona"]
    if persona_block is not None and not persona_block.is_system:
        sections.append(
            ("🗣", "Стиль речи", persona_block.title, persona_block.body)
        )

    emotion_block = selection["emotion"]
    if emotion_block is not None and not emotion_block.is_system:
        sections.append(
            (
                "🎭",
                "Эмоциональный тон",
                emotion_block.title,
                emotion_block.body,
            )
        )

    return sections


def _trim_escaped(text: str, limit: int) -> str:
    if utf16_len(html.escape(text)) <= limit:
        return text
    if limit <= 0:
        return ""

    ellipsis = "…"
    budget = limit - utf16_len(ellipsis)
    parts: list[str] = []
    used = 0
    for char in text:
        char_length = utf16_len(html.escape(char))
        if used + char_length > budget:
            break
        parts.append(char)
        used += char_length
    return "".join(parts).rstrip() + ellipsis


def _format_preview(
    channel_title: str,
    sections: list[tuple[str, str, str, str]],
) -> str:
    header = (
        "🧩 <b>Свои промпты</b>\n"
        f"<i>«{html.escape(channel_title)}»</i>"
    )
    if not sections:
        return (
            header
            + "\n\n<blockquote>Свои промпты не заданы. Создайте свой "
            "блок в /structure, /persona или /emotions.</blockquote>"
        )

    section_headers = [
        f"{emoji} <b>{label} — «{html.escape(title)}»</b>"
        for emoji, label, title, _ in sections
    ]
    fixed_length = (
        utf16_len(header)
        + sum(utf16_len(item) for item in section_headers)
        + utf16_len("<blockquote></blockquote>") * len(sections)
        + utf16_len("\n") * len(sections)
        + utf16_len("\n\n") * len(sections)
    )
    remaining = max(0, PREVIEW_LIMIT - fixed_length)
    parts = [header]

    for index, section in enumerate(sections):
        remaining_sections = len(sections) - index
        share = remaining // remaining_sections
        body = _trim_escaped(section[3], share)
        escaped_body = html.escape(body)
        parts.append(
            f"{section_headers[index]}\n"
            f"<blockquote>{escaped_body}</blockquote>"
        )
        remaining -= utf16_len(escaped_body)

    return "\n\n".join(parts)


def _format_system_prompt_preview(
    channel_title: str,
    sections: list[tuple[str, str]],
    max_chars: int,
) -> str:
    header = (
        "🧩 <b>Системный промпт</b>\n"
        f"<i>«{html.escape(channel_title)}»</i>"
    )
    footer = f"<i>Лимит: {max_chars} символов.</i>"
    if not sections:
        return f"{header}\n\n{footer}"

    section_headers = [
        f"<b>{label}:</b>"
        for label, _ in sections
    ]
    fixed_length = (
        utf16_len(header)
        + sum(utf16_len(item) for item in section_headers)
        + utf16_len("<blockquote></blockquote>") * len(sections)
        + utf16_len("\n") * len(sections)
        + utf16_len("\n\n") * len(sections)
        + utf16_len("\n\n")
        + utf16_len(footer)
    )
    remaining = max(0, PREVIEW_LIMIT - fixed_length)
    parts = [header]

    for index, (_, body) in enumerate(sections):
        remaining_sections = len(sections) - index
        share = remaining // remaining_sections
        trimmed = _trim_escaped(body, share)
        escaped_body = html.escape(trimmed)
        parts.append(
            f"{section_headers[index]}\n"
            f"<blockquote>{escaped_body}</blockquote>"
        )
        remaining -= utf16_len(escaped_body)

    parts.append(footer)
    return "\n\n".join(parts)


async def _send_preview(
    callback: types.CallbackQuery,
    channel_id: int,
) -> None:
    async with session_factory() as session:
        selection = await repos.get_channel_prompt_selection(
            session,
            channel_id,
        )
        channel = await repos.get_channel_by_id(session, channel_id)
        channel_title = (
            channel.title or channel.username or str(channel.id)
            if channel is not None
            else str(channel_id)
        )
        text = _format_preview(
            channel_title,
            _preview_sections(selection),
        )
        await session.commit()

    await callback.message.answer(text, parse_mode="HTML")
    await callback.answer()


async def show_system_prompt(
    message: types.Message,
    channel,
    selection: dict,
    settings_row,
) -> None:
    style_block = selection["style"]
    persona_block = selection["persona"]
    emotion_block = selection["emotion"]
    max_chars = resolve_max_chars(
        settings_row.post_length if settings_row else "medium",
        settings_row.post_length_custom if settings_row else None,
    )
    sections: list[tuple[str, str]] = []
    if style_block is not None:
        sections.append(("Структура и подача", style_block.body))
    if persona_block is not None:
        sections.append(("Образ автора", persona_block.body))
    if emotion_block is not None:
        sections.append(("Эмоциональный тон", emotion_block.body))

    text = _format_system_prompt_preview(
        channel_label(channel),
        sections,
        max_chars,
    )
    await message.answer(
        text,
        reply_markup=menu_back_keyboard(menu_ui.MENU_CONTENT_STYLE),
        parse_mode="HTML",
    )


__all__ = ["router"]

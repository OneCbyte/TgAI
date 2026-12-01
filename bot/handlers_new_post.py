import html

from aiogram import Bot, F, Router, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext

from bot import menu as menu_ui
from bot.deps import session_factory
from bot.keyboards import new_post_composition_keyboard
from bot.previews import fanout_draft_preview
from bot.states import NewPostStates
from db import repos


router = Router()


@router.message(Command("new_post"))
async def cmd_new_post(message: types.Message, state: FSMContext) -> None:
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
        access_denied = False
        if channel is not None:
            try:
                await repos.require_role(session, client_id, channel.id)
            except repos.AccessDenied:
                access_denied = True
        await session.commit()

    if access_denied:
        channel_label = channel.title or channel.username or str(channel.id)
        await message.answer(
            f"Канал «{channel_label}»: нет доступа. Обратись к владельцу."
        )
        return
    if channel is None:
        await message.answer("Сначала подключи канал: /connect")
        return
    if channel.status != "active":
        await message.answer(
            f"Текущий канал «{channel.title or channel.username}» неактивен. "
            "Проверь подключение перед созданием поста."
        )
        return

    channel_label = channel.title or channel.username or str(channel.id)
    await state.update_data(
        new_post_channel_id=channel.id,
        new_post_channel_label=channel_label,
        new_post_text_parts=[],
        new_post_image_file_ids=[],
    )
    await state.set_state(NewPostStates.collecting_content)
    await message.answer(
        "✍️ <b>Новый пост</b>\n"
        f"{menu_ui.format_hint('«' + html.escape(channel_label) + '»')}\n\n"
        "Пришлите текст и/или фото. Можно несколькими сообщениями, затем "
        "нажмите «Готово».",
        reply_markup=new_post_composition_keyboard(),
        parse_mode="HTML",
    )


@router.message(NewPostStates.collecting_content)
async def collect_new_post_content(
    message: types.Message,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    channel_title = data.get("new_post_channel_label", "текущий канал")
    if message.text and message.text.startswith("/"):
        await message.answer(
            f"Канал «{channel_title}»: сначала заверши создание поста "
            "кнопкой «Готово» или нажми «Отмена»."
        )
        return

    text_parts = data.get("new_post_text_parts", [])
    image_file_ids = data.get("new_post_image_file_ids", [])
    if not image_file_ids and data.get("new_post_image_file_id"):
        image_file_ids = [data["new_post_image_file_id"]]

    if message.photo:
        image_file_id = message.photo[-1].file_id
        if image_file_id not in image_file_ids:
            image_file_ids.append(image_file_id)
        content = message.caption
    else:
        content = message.text

    if content and content.strip():
        text_parts.append(content.strip())

    if not message.photo and not (content and content.strip()):
        await message.answer(
            f"Канал «{channel_title}»: пришли текст или фото с подписью. "
            "Фото без подписи тоже подходит."
        )
        return

    await state.update_data(
        new_post_text_parts=text_parts,
        new_post_image_file_ids=image_file_ids,
    )
    text_summary = (
        f"{len(text_parts)} фрагм."
        if text_parts
        else "не добавлен"
    )
    image_summary = (
        f"{len(image_file_ids)}"
        if image_file_ids
        else "не добавлено"
    )
    await message.answer(
        "✍️ <b>Новый пост</b>\n"
        f"{menu_ui.format_hint('«' + html.escape(channel_title) + '»')}\n\n"
        f"{menu_ui.format_bullet('Текст', text_summary)}\n"
        f"{menu_ui.format_bullet('Фото', image_summary)}\n\n"
        f"{menu_ui.format_hint('Отправьте ещё или нажмите «Готово».')}",
        reply_markup=new_post_composition_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "newpost:cancel", NewPostStates.collecting_content)
async def cancel_new_post(callback: types.CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    channel_title = data.get("new_post_channel_label", "текущий канал")
    await state.clear()
    await callback.answer(f"Канал «{channel_title}»: создание отменено")
    await callback.message.answer(f"Канал «{channel_title}»: создание поста отменено.")


@router.callback_query(F.data == "newpost:done", NewPostStates.collecting_content)
async def finish_new_post(
    callback: types.CallbackQuery,
    state: FSMContext,
    bot: Bot,
) -> None:
    data = await state.get_data()
    channel_id = data.get("new_post_channel_id")
    channel_title = data.get("new_post_channel_label", "текущий канал")
    text = "\n\n".join(data.get("new_post_text_parts", []))
    image_file_ids = data.get("new_post_image_file_ids", [])
    if not image_file_ids and data.get("new_post_image_file_id"):
        image_file_ids = [data["new_post_image_file_id"]]

    if not text.strip() and not image_file_ids:
        await callback.answer(
            f"Канал «{channel_title}»: добавь текст или фото перед завершением",
            show_alert=True,
        )
        return
    if channel_id is None:
        await state.clear()
        await callback.answer(
            f"Канал «{channel_title}»: сценарий устарел — запусти /new_post заново",
            show_alert=True,
        )
        return

    await callback.answer(f"Канал «{channel_title}»: создаю черновик…")
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=callback.from_user.id,
            tg_chat_id=callback.message.chat.id,
            username=callback.from_user.username,
            first_name=callback.from_user.first_name,
        )
        try:
            await repos.require_role(session, client_id, channel_id)
        except repos.AccessDenied:
            await session.rollback()
            await state.clear()
            await callback.message.answer(
                f"Канал «{channel_title}»: нет доступа. Выбери доступный канал "
                "через /list и начни заново."
            )
            return
        memberships = await repos.list_client_channels(session, client_id)
        membership_entry = next(
            (item for item in memberships if item["channel"].id == channel_id),
            None,
        )
        channel = membership_entry["channel"] if membership_entry else None
        if channel is None or channel.status != "active":
            await session.rollback()
            await state.clear()
            await callback.message.answer(
                f"Канал «{channel_title}» больше недоступен. Выбери доступный "
                "канал через /list и начни заново: /new_post."
            )
            return

        try:
            draft_id = await repos.create_draft(
                session,
                channel_id,
                grouped_news_id=None,
                text=text,
                image_file_ids=image_file_ids,
                created_by_client_id=client_id,
                source="manual",
            )
            await session.commit()
        except repos.DraftLimitExceeded:
            await session.rollback()
            await state.clear()
            await callback.message.answer(
                f"Канал «{channel_title}»: достигнут общий лимит ожидающих черновиков."
            )
            return

        channel_label = channel.title or channel.username or str(channel.id)

    async with session_factory() as preview_session:
        sent_count = await fanout_draft_preview(
            bot,
            preview_session,
            draft_id,
            text,
            version=1,
            channel_title=channel_label,
        )

    if sent_count == 0:
        await callback.message.answer(
            f"Канал «{channel_label}»: черновик создан, но нет участников "
            "с включёнными уведомлениями о согласовании."
        )
    await state.clear()

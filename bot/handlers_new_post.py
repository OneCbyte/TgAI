import logging

from aiogram import F, Router, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext

from bot.deps import session_factory
from bot.keyboards import new_post_composition_keyboard
from bot.keyboards_draft import draft_keyboard
from bot.render import preview_text, utf16_len
from bot.states import NewPostStates
from db import repos


logger = logging.getLogger(__name__)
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
        channel = await repos.get_active_channel(session, client_id)
        await session.commit()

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
        new_post_image_file_id=None,
    )
    await state.set_state(NewPostStates.collecting_content)
    await message.answer(
        f"Текущий канал: «{channel_label}». Пришли текст и/или фото. "
        "Можно отправить их несколькими сообщениями, затем нажми «Готово».",
        reply_markup=new_post_composition_keyboard(),
    )


@router.message(NewPostStates.collecting_content)
async def collect_new_post_content(
    message: types.Message,
    state: FSMContext,
) -> None:
    if message.text and message.text.startswith("/"):
        await message.answer(
            "Сначала заверши создание поста кнопкой «Готово» или нажми «Отмена»."
        )
        return

    data = await state.get_data()
    text_parts = data.get("new_post_text_parts", [])
    image_file_id = data.get("new_post_image_file_id")

    if message.photo:
        image_file_id = message.photo[-1].file_id
        content = message.caption
    else:
        content = message.text

    if content and content.strip():
        text_parts.append(content.strip())

    if not message.photo and not (content and content.strip()):
        await message.answer(
            "Пришли текст или фото с подписью. Фото без подписи тоже подходит."
        )
        return

    await state.update_data(
        new_post_text_parts=text_parts,
        new_post_image_file_id=image_file_id,
    )
    text_summary = f"Текста: {len(text_parts)} фрагм." if text_parts else "Текст не добавлен"
    image_summary = "фото добавлено" if image_file_id else "фото не добавлено"
    await message.answer(
        f"Принято: {text_summary}, {image_summary}. Можешь отправить ещё или нажать «Готово».",
        reply_markup=new_post_composition_keyboard(),
    )


@router.callback_query(F.data == "newpost:cancel", NewPostStates.collecting_content)
async def cancel_new_post(callback: types.CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer("Создание поста отменено")
    await callback.message.answer("Создание поста отменено.")


@router.callback_query(F.data == "newpost:done", NewPostStates.collecting_content)
async def finish_new_post(callback: types.CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    channel_id = data.get("new_post_channel_id")
    text = "\n\n".join(data.get("new_post_text_parts", []))
    image_file_id = data.get("new_post_image_file_id")

    if not text.strip() and not image_file_id:
        await callback.answer("Добавь текст или фото перед завершением", show_alert=True)
        return
    if channel_id is None:
        await state.clear()
        await callback.answer("Сценарий устарел — запусти /new_post заново", show_alert=True)
        return

    await callback.answer("Создаю черновик…")
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=callback.from_user.id,
            tg_chat_id=callback.message.chat.id,
            username=callback.from_user.username,
            first_name=callback.from_user.first_name,
        )
        channels = await repos.get_channels_by_client_id(session, client_id)
        channel = next((item for item in channels if item.id == channel_id), None)
        if channel is None or channel.status != "active":
            await session.rollback()
            await state.clear()
            await callback.message.answer(
                "Текущий канал больше недоступен. Выбери канал через /list и начни заново: /new_post."
            )
            return

        try:
            draft_id = await repos.create_draft(
                session,
                channel_id,
                cluster_id=None,
                text=text,
                image_file_id=image_file_id,
            )
            await session.commit()
        except repos.DraftLimitExceeded:
            await session.rollback()
            await state.clear()
            await callback.message.answer(
                "Достигнут лимит ожидающих черновиков для этого канала."
            )
            return

        draft = await repos.get_draft(session, draft_id)
        channel_label = channel.title or channel.username or str(channel.id)

    preview = f"Канал: {channel_label}\n\n{preview_text(draft.text, draft.version)}"
    preview_message = None
    if image_file_id and utf16_len(preview) <= 1024:
        try:
            preview_message = await callback.message.answer_photo(
                photo=image_file_id,
                caption=preview,
                reply_markup=draft_keyboard(draft_id),
            )
        except Exception:
            logger.exception("Не удалось показать фото в превью draft=%s", draft_id)

    if preview_message is None:
        if image_file_id:
            try:
                await callback.message.answer_photo(photo=image_file_id)
            except Exception:
                logger.exception("Не удалось показать фото в превью draft=%s", draft_id)
        preview_message = await callback.message.answer(
            preview,
            reply_markup=draft_keyboard(draft_id),
        )

    async with session_factory() as session:
        await repos.set_draft_preview_id(
            session,
            draft_id,
            preview_message.message_id,
        )
        await session.commit()

    await state.clear()

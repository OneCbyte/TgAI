from aiogram import F, Router, types
from aiogram.fsm.context import FSMContext

from bot.deps import get_arq, session_factory
from bot.keyboards_draft import closed_keyboard, draft_keyboard
from bot.render import preview_text
from bot.states import EditDraft
from db import repos


router = Router()


async def _load_owned(session, draft_id, tg_user_id):
    ctx = await repos.get_draft_context(session, draft_id)
    if ctx is None:
        return None
    if ctx["owner_tg_user_id"] != tg_user_id:
        return None
    return ctx


@router.callback_query(F.data == "noop")
async def handle_noop(callback: types.CallbackQuery) -> None:
    await callback.answer()


@router.callback_query(F.data.startswith("draft:approve:"))
async def approve_draft(callback: types.CallbackQuery) -> None:
    draft_id = int(callback.data.split(":")[2])
    async with session_factory() as session:
        ctx = await _load_owned(session, draft_id, callback.from_user.id)
        if ctx is None:
            await callback.answer("Нет доступа", show_alert=True)
            return
        if ctx["draft"].status != "pending":
            await callback.answer("Черновик уже обработан")
            return
        await repos.set_draft_status(session, draft_id, "approved")
        await session.commit()

    arq = await get_arq()
    await arq.enqueue_job("publish_draft", draft_id)
    try:
        await callback.message.edit_reply_markup(
            reply_markup=closed_keyboard("✅ Одобрено")
        )
    except Exception:
        pass
    await callback.answer("Публикую…")


@router.callback_query(F.data.startswith("draft:reject:"))
async def reject_draft(callback: types.CallbackQuery) -> None:
    draft_id = int(callback.data.split(":")[2])
    async with session_factory() as session:
        ctx = await _load_owned(session, draft_id, callback.from_user.id)
        if ctx is None:
            await callback.answer("Нет доступа", show_alert=True)
            return
        if ctx["draft"].status != "pending":
            await callback.answer("Черновик уже обработан")
            return
        await repos.set_draft_status(session, draft_id, "rejected")
        await session.commit()

    try:
        await callback.message.edit_reply_markup(
            reply_markup=closed_keyboard("❌ Отклонено")
        )
    except Exception:
        pass
    await callback.answer("Отклонено")


@router.callback_query(F.data.startswith("draft:edit:"))
async def edit_draft(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    draft_id = int(callback.data.split(":")[2])
    async with session_factory() as session:
        ctx = await _load_owned(session, draft_id, callback.from_user.id)
        if ctx is None:
            await callback.answer("Нет доступа", show_alert=True)
            return
        if ctx["draft"].status != "pending":
            await callback.answer("Черновик уже обработан")
            return

    await state.set_state(EditDraft.waiting_content)
    await state.update_data(draft_id=draft_id)
    await callback.message.answer(
        "Пришли новый текст поста (можно фото с подписью — заменю картинку)."
    )
    await callback.answer()


@router.message(EditDraft.waiting_content)
async def receive_draft_content(message: types.Message, state: FSMContext) -> None:
    if message.photo:
        new_text = message.caption or ""
        image_file_id = message.photo[-1].file_id
    else:
        new_text = message.text or ""
        image_file_id = None

    if not new_text.strip():
        await message.answer("Пустой текст, пришли ещё раз")
        return

    data = await state.get_data()
    draft_id = data["draft_id"]
    async with session_factory() as session:
        await repos.update_draft(
            session,
            draft_id,
            text=new_text,
            image_file_id=image_file_id,
        )
        await session.commit()
        draft_context = await repos.get_draft_context(session, draft_id)
        draft = draft_context["draft"]
        channel = draft_context["channel"]

    channel_label = channel.title or channel.username or str(channel.id)
    await message.answer(
        f"Канал: {channel_label}\n\n{preview_text(draft.text, draft.version)}",
        reply_markup=draft_keyboard(draft_id),
    )
    await state.clear()

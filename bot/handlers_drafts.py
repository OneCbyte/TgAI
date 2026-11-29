from aiogram import Bot, F, Router, types
from aiogram.fsm.context import FSMContext

from bot.deps import get_arq, session_factory
from bot.previews import close_draft_previews, refresh_draft_previews
from bot.states import EditDraft
from db import repos


router = Router()


async def _load_accessible(
    session,
    draft_id: int,
    tg_user_id: int,
    tg_chat_id: int,
    username: str | None,
    first_name: str | None,
):
    ctx = await repos.get_draft_context(session, draft_id)
    if ctx is None:
        return None

    client_id = await repos.upsert_client(
        session,
        tg_user_id=tg_user_id,
        tg_chat_id=tg_chat_id,
        username=username,
        first_name=first_name,
    )
    try:
        await repos.require_role(
            session,
            client_id,
            ctx["channel"].id,
            roles=("owner", "admin"),
        )
    except repos.AccessDenied:
        ctx["access_denied"] = True
        return ctx

    ctx["actor_client_id"] = client_id
    return ctx


def _channel_title(ctx: dict) -> str:
    channel = ctx["channel"]
    return channel.title or channel.username or str(channel.id)


@router.callback_query(F.data == "noop")
async def handle_noop(callback: types.CallbackQuery) -> None:
    await callback.answer()


@router.callback_query(F.data.startswith("draft:approve:"))
async def approve_draft(callback: types.CallbackQuery, bot: Bot) -> None:
    draft_id = int(callback.data.split(":")[2])
    actor_label = (
        f"@{callback.from_user.username}"
        if callback.from_user.username
        else f"ID {callback.from_user.id}"
    )
    status_after_cas = None
    channel_title = None
    async with session_factory() as session:
        ctx = await _load_accessible(
            session,
            draft_id,
            callback.from_user.id,
            callback.message.chat.id,
            callback.from_user.username,
            callback.from_user.first_name,
        )
        if ctx is None:
            await callback.answer("Черновик не найден", show_alert=True)
            return
        if ctx.get("access_denied"):
            await callback.answer(
                f"Канал «{_channel_title(ctx)}»: нет доступа к черновику",
                show_alert=True,
            )
            return
        channel_title = _channel_title(ctx)
        approved = await repos.approve_draft_cas(
            session,
            draft_id,
            ctx["actor_client_id"],
        )
        await session.commit()
        if not approved:
            draft = await repos.get_draft(session, draft_id)
            if draft is not None:
                await session.refresh(draft)
                status_after_cas = draft.status
            await session.commit()

    if not approved:
        status = status_after_cas or "не найден"
        async with session_factory() as session:
            await close_draft_previews(
                bot,
                session,
                draft_id,
                f"Статус: {status}",
            )
        await callback.answer(
            f"Канал «{channel_title}»: уже обработано ({status})",
            show_alert=True,
        )
        return

    arq = await get_arq()
    await arq.enqueue_job("publish_draft", draft_id)
    async with session_factory() as session:
        await close_draft_previews(
            bot,
            session,
            draft_id,
            f"✅ Одобрено: {actor_label}",
        )
    await callback.answer(f"Канал «{channel_title}»: публикую…")


@router.callback_query(F.data.startswith("draft:reject:"))
async def reject_draft(callback: types.CallbackQuery, bot: Bot) -> None:
    draft_id = int(callback.data.split(":")[2])
    actor_label = (
        f"@{callback.from_user.username}"
        if callback.from_user.username
        else f"ID {callback.from_user.id}"
    )
    status_after_cas = None
    channel_title = None
    async with session_factory() as session:
        ctx = await _load_accessible(
            session,
            draft_id,
            callback.from_user.id,
            callback.message.chat.id,
            callback.from_user.username,
            callback.from_user.first_name,
        )
        if ctx is None:
            await callback.answer("Черновик не найден", show_alert=True)
            return
        if ctx.get("access_denied"):
            await callback.answer(
                f"Канал «{_channel_title(ctx)}»: нет доступа к черновику",
                show_alert=True,
            )
            return
        channel = ctx["channel"]
        channel_title = channel.title or channel.username or str(channel.id)
        rejected = await repos.reject_draft_cas(
            session,
            draft_id,
            ctx["actor_client_id"],
        )
        await session.commit()
        if not rejected:
            draft = await repos.get_draft(session, draft_id)
            if draft is not None:
                await session.refresh(draft)
                status_after_cas = draft.status
            await session.commit()

    if not rejected:
        status = status_after_cas or "не найден"
        async with session_factory() as session:
            await close_draft_previews(
                bot,
                session,
                draft_id,
                f"Статус: {status}",
            )
        await callback.answer(
            f"Канал «{channel_title}»: уже обработано ({status})",
            show_alert=True,
        )
        return

    async with session_factory() as session:
        await close_draft_previews(
            bot,
            session,
            draft_id,
            f"❌ Отклонено: {actor_label}",
        )
    await callback.answer(f"Канал «{channel_title}»: отклонено")


@router.callback_query(F.data.startswith("draft:edit:"))
async def edit_draft(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    draft_id = int(callback.data.split(":")[2])
    async with session_factory() as session:
        ctx = await _load_accessible(
            session,
            draft_id,
            callback.from_user.id,
            callback.message.chat.id,
            callback.from_user.username,
            callback.from_user.first_name,
        )
        if ctx is None:
            await callback.answer("Черновик не найден", show_alert=True)
            return
        if ctx.get("access_denied"):
            await callback.answer(
                f"Канал «{_channel_title(ctx)}»: нет доступа к черновику",
                show_alert=True,
            )
            return
        if ctx["draft"].status != "pending":
            channel = ctx["channel"]
            channel_title = channel.title or channel.username or str(channel.id)
            await callback.answer(
                f"Канал «{channel_title}»: черновик уже обработан, редактирование недоступно",
                show_alert=True,
            )
            return
        channel = ctx["channel"]
        channel_title = channel.title or channel.username or str(channel.id)

    await state.set_state(EditDraft.waiting_content)
    await state.update_data(draft_id=draft_id, channel_title=channel_title)
    await callback.message.answer(
        f"Канал «{channel_title}»: пришли новый текст поста "
        "(можно фото с подписью — заменю картинку)."
    )
    await callback.answer()


@router.message(EditDraft.waiting_content)
async def receive_draft_content(
    message: types.Message,
    state: FSMContext,
    bot: Bot,
) -> None:
    data = await state.get_data()
    channel_title_hint = data.get("channel_title")
    if message.photo:
        new_text = message.caption or ""
        image_file_id = message.photo[-1].file_id
    else:
        new_text = message.text or ""
        image_file_id = None

    if not new_text.strip() and image_file_id is None:
        title_prefix = f"Канал «{channel_title_hint}»: " if channel_title_hint else ""
        await message.answer(f"{title_prefix}пришли текст или фото для черновика.")
        return

    draft_id = data["draft_id"]
    async with session_factory() as session:
        draft_context = await _load_accessible(
            session,
            draft_id,
            message.from_user.id,
            message.chat.id,
            message.from_user.username,
            message.from_user.first_name,
        )
        if draft_context is None:
            await session.rollback()
            await state.clear()
            await message.answer("Черновик не найден.")
            return
        if draft_context.get("access_denied"):
            await session.rollback()
            await state.clear()
            await message.answer(
                f"Канал «{_channel_title(draft_context)}»: нет доступа к черновику."
            )
            return
        channel_title = _channel_title(draft_context)
        updated = await repos.update_draft_cas(
            session,
            draft_id,
            text=new_text if new_text.strip() else None,
            image_file_id=image_file_id,
            image_file_ids=[image_file_id] if image_file_id else [],
            image_urls=[],
        )
        if not updated:
            await session.rollback()
            await state.clear()
            await message.answer(
                "Черновик уже обработан, редактирование недоступно\n"
                f"Канал: «{channel_title}»"
            )
            return
        await session.commit()
        draft = draft_context["draft"]
        await session.refresh(draft)
        version = draft.version
        preview_content = draft.text
        await session.commit()
        await refresh_draft_previews(
            bot,
            session,
            draft_id,
            text=preview_content,
            version=version,
            channel_title=channel_title,
        )

    await message.answer(f"Канал «{channel_title}»: изменения сохранены, превью обновлено.")
    await state.clear()

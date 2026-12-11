import logging
from types import SimpleNamespace

from aiogram import Bot, F, Router, types
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext

from bot.deps import get_arq, session_factory
from bot.keyboards_draft import edit_draft_keyboard
from bot.previews import (
    close_draft_previews,
    delete_draft_previews,
    refresh_draft_previews,
)
from bot.states import EditDraft
from bot.ui import callback_int
from config import settings
from db import repos
from gen.generate import generate_post_from_group, resolve_max_chars
from llm.usage import usage_scope


logger = logging.getLogger(__name__)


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


async def _update_edit_prompt(bot, data: dict, text: str) -> None:
    chat_id = data.get("edit_prompt_chat_id")
    message_id = data.get("edit_prompt_message_id")
    if not chat_id or not message_id:
        return
    try:
        await bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=text,
        )
    except TelegramAPIError:
        logger.warning(
            "Не удалось обновить сообщение редактирования chat=%s message=%s",
            chat_id,
            message_id,
            exc_info=True,
        )


def _draft_title(text: str) -> str:
    for line in text.splitlines():
        title = line.strip().lstrip("#").strip()
        if title:
            return title[:120]
    return "Ручной пост"


def _manual_original_text(draft) -> str | None:
    meta = draft.generation_meta
    if not isinstance(meta, dict):
        return None
    original_text = meta.get("original_text")
    if isinstance(original_text, str) and original_text.strip():
        return original_text
    return None


def _draft_id_from_callback(callback: types.CallbackQuery) -> int | None:
    return callback_int(callback.data, 2)


def _block_meta(block) -> dict | None:
    if block is None:
        return None
    return {
        "id": block.id,
        "code": block.code,
        "version": block.version,
        "is_system": int(block.is_system),
    }


def _make_llm_client():
    # Manual styling is an explicit AI action: never silently fall back to
    # MockLLMClient, because it would replace the draft with a stub text.
    from llm.deepseek import build_generator_client

    client = build_generator_client()
    if not client.api_key:
        raise RuntimeError(
            "DEEPSEEK_GENERATOR_API_KEY не задан "
            "(legacy DEEPSEEK_API_KEY тоже пуст)"
        )
    return client


def _generation_params(selection: dict) -> tuple[dict, int]:
    settings_row = selection["settings"]
    style_block = selection["style"]
    persona_block = selection["persona"]
    emotion_block = selection["emotion"]
    post_length = settings_row.post_length if settings_row else "medium"
    post_length_custom = (
        settings_row.post_length_custom if settings_row else None
    )
    max_chars = resolve_max_chars(post_length, post_length_custom)
    return (
        {
            "post_length": post_length,
            "post_length_custom": post_length_custom,
            "style_prompt": (
                style_block.body if style_block is not None else None
            ),
            "persona_prompt": (
                persona_block.body if persona_block is not None else None
            ),
            "emotion_prompt": (
                emotion_block.body if emotion_block is not None else None
            ),
        },
        max_chars,
    )


@router.callback_query(F.data == "noop")
async def handle_noop(callback: types.CallbackQuery) -> None:
    await callback.answer()


@router.callback_query(F.data.startswith("draft:approve:"))
async def approve_draft(callback: types.CallbackQuery, bot: Bot) -> None:
    draft_id = _draft_id_from_callback(callback)
    if draft_id is None:
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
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
        await delete_draft_previews(bot, session, draft_id)
    await callback.answer(f"Канал «{channel_title}»: публикую…")


@router.callback_query(F.data.startswith("draft:reject:"))
async def reject_draft(callback: types.CallbackQuery, bot: Bot) -> None:
    draft_id = _draft_id_from_callback(callback)
    if draft_id is None:
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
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
        await delete_draft_previews(bot, session, draft_id)
    await callback.answer(f"Канал «{channel_title}»: отклонено")


@router.callback_query(F.data.startswith("draft:stylize:"))
async def stylize_draft(callback: types.CallbackQuery, bot: Bot) -> None:
    try:
        draft_id = int(callback.data.split(":")[2])
    except (ValueError, IndexError):
        await callback.answer("Некорректная кнопка", show_alert=True)
        return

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

        draft = ctx["draft"]
        channel = ctx["channel"]
        channel_title = _channel_title(ctx)
        if draft.source != "manual":
            await callback.answer(
                "Стилизация доступна только для ручных черновиков",
                show_alert=True,
            )
            return
        if draft.status != "pending":
            await callback.answer(
                f"Канал «{channel_title}»: черновик уже обработан",
                show_alert=True,
            )
            return

        original_text = _manual_original_text(draft)
        if original_text is None:
            original_text = draft.text or ""
        source_text = original_text.strip()
        if not source_text:
            await callback.answer(
                "Добавь текст в черновик, чтобы применить стилизацию",
                show_alert=True,
            )
            return

        # Manual styling works on in-memory objects: the draft is not an event,
        # so it must not create grouped_news/grouped_news_sources rows.
        title = _draft_title(source_text)
        selection = await repos.get_channel_prompt_selection(session, channel.id)
        params, max_chars = _generation_params(selection)
        style_meta = _block_meta(selection["style"])
        persona_meta = _block_meta(selection["persona"])
        emotion_meta = _block_meta(selection["emotion"])
        base_meta = (
            dict(draft.generation_meta)
            if isinstance(draft.generation_meta, dict)
            else {}
        )
        channel_id = channel.id

    group = SimpleNamespace(title=title)
    sources = [
        SimpleNamespace(
            source_name="Ручной черновик",
            title=title,
            body=source_text,
        )
    ]

    await callback.answer("🎨 Стилизую…")
    try:
        llm_client = _make_llm_client()
        with usage_scope(
            channel_id=channel_id,
            purpose="manual_stylize",
        ):
            styled_text = await generate_post_from_group(
                group,
                sources,
                topic_name="",
                llm_client=llm_client,
                prompt_id="stylize_v1",
                **params,
            )
    except Exception:
        logger.exception(
            "manual stylize failed draft=%s channel=%s",
            draft_id,
            channel_id,
        )
        detail = (
            "не задан DEEPSEEK_GENERATOR_API_KEY"
            if not (
                settings.deepseek_generator_api_key
                or settings.deepseek_api_key
            )
            else "попробуй ещё раз"
        )
        await callback.message.answer(
            f"Канал «{channel_title}»: не удалось применить стилизацию, "
            f"{detail}."
        )
        return

    if not styled_text.strip():
        await callback.message.answer(
            f"Канал «{channel_title}»: модель вернула пустой текст."
        )
        return

    model = getattr(llm_client, "model", None)
    if not isinstance(model, str):
        model = None
    generation_meta = dict(base_meta)
    generation_meta.update(
        {
            "style": style_meta,
            "persona": persona_meta,
            "emotion": emotion_meta,
            "max_chars": max_chars,
            "model": model,
            "source_count": len(sources),
            "mode": "manual_stylize",
            "original_text": original_text,
        }
    )

    async with session_factory() as session:
        updated = await repos.update_draft_cas(
            session,
            draft_id,
            text=styled_text,
            generation_meta=generation_meta,
        )
        if not updated:
            await session.rollback()
            await callback.message.answer(
                f"Канал «{channel_title}»: черновик уже обработан, "
                "стилизация не сохранена."
            )
            return
        await session.commit()
        draft = await repos.get_draft(session, draft_id)
        version = draft.version if draft is not None else 1
        await refresh_draft_previews(
            bot,
            session,
            draft_id,
            text=styled_text,
            version=version,
            channel_title=channel_title,
        )
        await session.commit()


@router.callback_query(F.data.startswith("draft:restore:"))
async def restore_original_text(
    callback: types.CallbackQuery,
    bot: Bot,
) -> None:
    draft_id = _draft_id_from_callback(callback)
    if draft_id is None:
        await callback.answer("Некорректная кнопка", show_alert=True)
        return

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

        draft = ctx["draft"]
        channel_title = _channel_title(ctx)
        if draft.source != "manual":
            await callback.answer(
                "Исходный текст доступен только для ручных черновиков",
                show_alert=True,
            )
            return
        if draft.status != "pending":
            await callback.answer(
                f"Канал «{channel_title}»: черновик уже обработан",
                show_alert=True,
            )
            return
        original_text = _manual_original_text(draft)
        if original_text is None:
            await callback.answer(
                "Исходный текст для этого черновика не найден",
                show_alert=True,
            )
            return

    await callback.answer("↩️ Возвращаю исходный текст…")
    async with session_factory() as session:
        updated = await repos.update_draft_cas(
            session,
            draft_id,
            text=original_text,
        )
        if not updated:
            await session.rollback()
            await callback.message.answer(
                f"Канал «{channel_title}»: черновик уже обработан, "
                "исходный текст не восстановлен."
            )
            return
        await session.commit()
        draft = await repos.get_draft(session, draft_id)
        version = draft.version if draft is not None else 1
        await refresh_draft_previews(
            bot,
            session,
            draft_id,
            text=original_text,
            version=version,
            channel_title=channel_title,
        )
        await session.commit()


@router.callback_query(F.data.startswith("draft:retry:"))
async def retry_publication(
    callback: types.CallbackQuery,
    bot: Bot,
) -> None:
    draft_id = _draft_id_from_callback(callback)
    if draft_id is None:
        await callback.answer("Некорректная кнопка", show_alert=True)
        return

    channel_title = "канал"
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
                f"Канал «{_channel_title(ctx)}»: нет доступа",
                show_alert=True,
            )
            return
        draft = ctx["draft"]
        channel = ctx["channel"]
        channel_title = _channel_title(ctx)
        if draft.status != "approved":
            await callback.answer(
                f"Канал «{channel_title}»: черновик не готов к публикации",
                show_alert=True,
            )
            return
        if channel.status != "active":
            await callback.answer(
                f"Канал «{channel_title}»: канал неактивен",
                show_alert=True,
            )
            return
        publication = await repos.get_publication_by_draft(session, draft_id)
        if publication is not None and publication.status != "failed":
            await callback.answer(
                f"Канал «{channel_title}»: публикация уже {publication.status}",
                show_alert=True,
            )
            return
        await session.commit()

    try:
        arq = await get_arq()
        await arq.enqueue_job("publish_draft", draft_id)
    except Exception:
        logger.exception("retry publication enqueue failed draft=%s", draft_id)
        await callback.answer(
            f"Канал «{channel_title}»: не удалось запустить повтор",
            show_alert=True,
        )
        return

    await callback.answer(f"Канал «{channel_title}»: публикую повторно…")


@router.callback_query(F.data.startswith("draft:edit:"))
async def edit_draft(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    draft_id = _draft_id_from_callback(callback)
    if draft_id is None:
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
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
    prompt = await callback.message.answer(
        f"Канал «{channel_title}»: пришли новый текст поста "
        "(можно фото с подписью — заменю картинку).",
        reply_markup=edit_draft_keyboard(draft_id),
    )
    await state.update_data(
        edit_prompt_chat_id=prompt.chat.id,
        edit_prompt_message_id=prompt.message_id,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("draft:edit_cancel:"))
async def cancel_edit_draft(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    try:
        draft_id = int(callback.data.split(":")[2])
    except (ValueError, IndexError):
        await callback.answer("Некорректная кнопка", show_alert=True)
        return

    data = await state.get_data()
    active_draft_id = data.get("draft_id")
    if active_draft_id is not None and active_draft_id != draft_id:
        await callback.answer(
            "Это редактирование уже неактивно",
            show_alert=True,
        )
        return

    channel_title = data.get("channel_title")
    await state.clear()
    await callback.answer("Редактирование отменено")
    text = (
        f"Канал «{channel_title}»: редактирование отменено."
        if channel_title
        else "Редактирование отменено."
    )
    try:
        await callback.message.edit_text(text)
    except TelegramAPIError:
        await callback.message.answer(text)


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
            image_file_ids=[image_file_id] if image_file_id else None,
            image_urls=[] if image_file_id else None,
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

    await message.answer(
        f"Канал «{channel_title}»: изменения сохранены, превью обновлено."
    )
    await _update_edit_prompt(
        bot,
        data,
        f"Канал «{channel_title}»: изменения сохранены.",
    )
    await state.clear()

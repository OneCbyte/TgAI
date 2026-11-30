import logging

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
)
from sqlalchemy.ext.asyncio import AsyncSession

from bot.keyboards_draft import closed_keyboard, draft_keyboard
from bot.render import preview_text, trim_plain, utf16_len
from db import repos


logger = logging.getLogger(__name__)


def _draft_images(draft) -> list[str]:
    file_ids = draft.image_file_ids or ([draft.image_file_id] if draft.image_file_id else [])
    image_urls = draft.image_urls or ([draft.image_url] if draft.image_url else [])
    return list(dict.fromkeys([*file_ids, *image_urls]))


def _preview_caption(preview: str, extra_count: int) -> str:
    if extra_count <= 0:
        return trim_plain(preview, 1024)
    note = f"\n\n🖼 +{extra_count} фото ещё (появятся при публикации)"
    return trim_plain(preview, 1024 - utf16_len(note)) + note


async def _send_preview_photo(bot, chat_id, draft_id, preview, images):
    caption = _preview_caption(preview, len(images) - 1)
    return await bot.send_photo(
        chat_id=chat_id,
        photo=images[0],
        caption=caption,
        reply_markup=draft_keyboard(draft_id),
    )


async def _send_preview_message(bot, chat_id, draft_id, preview, images):
    if not images:
        return await bot.send_message(
            chat_id=chat_id,
            text=preview,
            reply_markup=draft_keyboard(draft_id),
        )
    try:
        return await _send_preview_photo(bot, chat_id, draft_id, preview, images)
    except Exception:
        logger.warning(
            "Не удалось отправить фото превью draft=%s; отправляю текст",
            draft_id,
            exc_info=True,
        )
        return await bot.send_message(
            chat_id=chat_id,
            text=preview,
            reply_markup=draft_keyboard(draft_id),
        )


async def fanout_draft_preview(
    bot: Bot,
    session: AsyncSession,
    draft_id: int,
    text: str,
    version: int,
    channel_title: str,
) -> int:
    context = await repos.get_draft_context(session, draft_id)
    if context is None:
        await session.commit()
        return 0

    members = await repos.list_members(session, context["channel"].id)
    recipients = [
        (member["client"].id, member["client"].tg_chat_id)
        for member in members
        if member["notify_approvals"] == 1
        and member["client"].tg_chat_id is not None
        and not member["client"].is_bot_blocked
    ]
    # End the read transaction before making Telegram API calls.
    await session.commit()

    images = _draft_images(context["draft"])
    preview = (
        f"Канал: {channel_title}\n\n"
        f"{preview_text(text, version, context['draft'].source_links)}"
    )
    sent_count = 0
    for client_id, chat_id in recipients:
        try:
            message = await _send_preview_message(
                bot,
                chat_id,
                draft_id,
                preview,
                images,
            )
        except (TelegramBadRequest, TelegramForbiddenError) as exc:
            logger.warning(
                "Не удалось отправить превью draft=%s client=%s chat=%s: %s",
                draft_id,
                client_id,
                chat_id,
                exc,
            )
            if isinstance(exc, TelegramForbiddenError) or (
                "chat not found" in str(exc).lower()
            ):
                try:
                    await repos.mark_client_blocked(session, chat_id)
                    await session.commit()
                except Exception:
                    await session.rollback()
                    logger.exception(
                        "Не удалось пометить клиента заблокированным chat=%s",
                        chat_id,
                    )
            continue
        except Exception:
            logger.exception(
                "Не удалось отправить превью draft=%s client=%s chat=%s",
                draft_id,
                client_id,
                chat_id,
            )
            continue

        sent_count += 1
        try:
            await repos.upsert_draft_preview(
                session,
                draft_id,
                client_id,
                chat_id,
                message.message_id,
            )
            # Persist each preview and release the transaction before the next send.
            await session.commit()
        except Exception:
            await session.rollback()
            logger.exception(
                "Не удалось сохранить превью draft=%s client=%s",
                draft_id,
                client_id,
            )

    return sent_count


async def close_draft_previews(
    bot: Bot,
    session: AsyncSession,
    draft_id: int,
    label: str,
) -> None:
    context = await repos.get_draft_context(session, draft_id)
    previews = await repos.list_draft_previews(session, draft_id)
    targets = [(preview.chat_id, preview.message_id) for preview in previews]
    if context is not None:
        channel = context["channel"]
        channel_title = channel.title or channel.username or str(channel.id)
        closed_label = f"Канал «{channel_title}»: {label}"
        if len(closed_label) > 64:
            suffix = f"…»: {label}"
            title_length = max(1, 64 - len("Канал «") - len(suffix))
            closed_label = f"Канал «{channel_title[:title_length]}{suffix}"
        closed_label = closed_label[:64]
    else:
        closed_label = label[:64]
    await session.commit()
    for chat_id, message_id in targets:
        try:
            await bot.edit_message_reply_markup(
                chat_id=chat_id,
                message_id=message_id,
                reply_markup=closed_keyboard(closed_label),
            )
        except TelegramAPIError:
            logger.warning(
                "Не удалось закрыть превью draft=%s chat=%s message=%s",
                draft_id,
                chat_id,
                message_id,
                exc_info=True,
            )


async def refresh_draft_previews(
    bot: Bot,
    session: AsyncSession,
    draft_id: int,
    text: str,
    version: int,
    channel_title: str,
) -> None:
    await repos.mark_previews_stale(session, draft_id)
    await session.commit()
    await close_draft_previews(bot, session, draft_id, "⚠️ Версия устарела")
    await fanout_draft_preview(
        bot,
        session,
        draft_id,
        text,
        version,
        channel_title,
    )

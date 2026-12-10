import html
import logging

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
)
from aiogram.types import LinkPreviewOptions
from sqlalchemy.ext.asyncio import AsyncSession

from bot.keyboards_draft import closed_keyboard, draft_keyboard
from bot.render import preview_text, utf16_len
from db import repos


logger = logging.getLogger(__name__)
NO_LINK_PREVIEW = LinkPreviewOptions(is_disabled=True)


def _draft_images(draft) -> list[str]:
    file_ids = draft.image_file_ids or ([draft.image_file_id] if draft.image_file_id else [])
    image_urls = draft.image_urls or ([draft.image_url] if draft.image_url else [])
    return list(dict.fromkeys([*file_ids, *image_urls]))


LONG_CAPTION_NOTE = (
    "⚠️ Длинный текст: при публикации уйдёт отдельным сообщением, "
    "фото — следом."
)


def _preview_caption(
    text: str,
    version: int,
    source_links: list[dict] | None,
    channel_title: str,
    extra_count: int,
    notice: str = "",
) -> str:
    prefix = f"Канал: {html.escape(channel_title)}"
    note = (
        f"\n\n🖼 +{extra_count} фото ещё (появятся при публикации)"
        if extra_count > 0
        else ""
    )
    if notice:
        note += f"\n\n{notice}"
    limit = 1024 - utf16_len(prefix) - utf16_len(note) - 2
    body = preview_text(
        text,
        version,
        source_links,
        limit=max(0, limit),
        include_actions=False,
    )
    if "…" in body and not notice:
        return _preview_caption(
            text,
            version,
            source_links,
            channel_title,
            extra_count,
            notice=LONG_CAPTION_NOTE,
        )
    return f"{prefix}\n\n{body}{note}"


async def _send_preview_photo(
    bot,
    chat_id,
    draft_id,
    caption,
    images,
    *,
    allow_stylize: bool = False,
    allow_restore: bool = False,
):
    return await bot.send_photo(
        chat_id=chat_id,
        photo=images[0],
        caption=caption,
        parse_mode="HTML",
        reply_markup=draft_keyboard(
            draft_id,
            allow_stylize=allow_stylize,
            allow_restore=allow_restore,
        ),
    )


async def _send_preview_message(
    bot,
    chat_id,
    draft_id,
    preview,
    caption,
    images,
    *,
    allow_stylize: bool = False,
    allow_restore: bool = False,
):
    if not images:
        return await bot.send_message(
            chat_id=chat_id,
            text=preview,
            parse_mode="HTML",
            reply_markup=draft_keyboard(
                draft_id,
                allow_stylize=allow_stylize,
                allow_restore=allow_restore,
            ),
            link_preview_options=NO_LINK_PREVIEW,
        )
    try:
        return await _send_preview_photo(
            bot,
            chat_id,
            draft_id,
            caption,
            images,
            allow_stylize=allow_stylize,
            allow_restore=allow_restore,
        )
    except Exception:
        logger.warning(
            "Не удалось отправить фото превью draft=%s; отправляю текст",
            draft_id,
            exc_info=True,
        )
        return await bot.send_message(
            chat_id=chat_id,
            text=preview,
            parse_mode="HTML",
            reply_markup=draft_keyboard(
                draft_id,
                allow_stylize=allow_stylize,
                allow_restore=allow_restore,
            ),
            link_preview_options=NO_LINK_PREVIEW,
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
    allow_stylize = context["draft"].source == "manual"
    meta = context["draft"].generation_meta
    allow_restore = (
        allow_stylize
        and isinstance(meta, dict)
        and isinstance(meta.get("original_text"), str)
        and bool(meta["original_text"].strip())
    )
    # End the read transaction before making Telegram API calls.
    await session.commit()

    images = _draft_images(context["draft"])
    source_links = context["draft"].source_links
    prefix = f"Канал: {html.escape(channel_title)}"
    body = preview_text(
        text,
        version,
        source_links,
        limit=max(0, 4096 - utf16_len(prefix) - 2),
    )
    preview = f"{prefix}\n\n{body}"
    caption = _preview_caption(
        text,
        version,
        source_links,
        channel_title,
        len(images) - 1,
    )
    sent_count = 0
    for client_id, chat_id in recipients:
        try:
            message = await _send_preview_message(
                bot,
                chat_id,
                draft_id,
                preview,
                caption,
                images,
                allow_stylize=allow_stylize,
                allow_restore=allow_restore,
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


async def delete_draft_previews(
    bot: Bot,
    session: AsyncSession,
    draft_id: int,
) -> None:
    previews = await repos.list_draft_previews(session, draft_id)
    targets = [(preview.chat_id, preview.message_id) for preview in previews]
    await session.commit()
    for chat_id, message_id in targets:
        try:
            await bot.delete_message(
                chat_id=chat_id,
                message_id=message_id,
            )
        except TelegramAPIError:
            logger.warning(
                "Не удалось удалить превью draft=%s chat=%s message=%s",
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

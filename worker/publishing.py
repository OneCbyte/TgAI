import asyncio
import logging

from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)

from bot.render import render_post_html, utf16_len
from db import repos


logger = logging.getLogger(__name__)


async def _send_with_retry(send):
    try:
        return await send()
    except TelegramRetryAfter as exc:
        await asyncio.sleep(exc.retry_after)
        return await send()


def _access_channel_status(exc: Exception) -> str | None:
    error_text = str(exc).lower()
    if "chat not found" in error_text:
        return "deleted"
    if isinstance(exc, TelegramForbiddenError) or "not enough rights" in error_text:
        return "paused_no_rights"
    return None


async def _send_post(ctx: dict, draft, channel, html_text: str, mode: str):
    bot = ctx["bot"]
    chat_id = channel.tg_channel_id
    if mode == "text":
        return await _send_with_retry(
            lambda: bot.send_message(chat_id, html_text, parse_mode="HTML")
        )

    photo = draft.image_file_id or draft.image_url
    try:
        return await _send_with_retry(
            lambda: bot.send_photo(
                chat_id,
                photo=photo,
                caption=html_text or None,
                parse_mode="HTML" if html_text else None,
            )
        )
    except TelegramRetryAfter:
        raise
    except (TelegramForbiddenError, TelegramBadRequest) as exc:
        if _access_channel_status(exc) is not None or not draft.text.strip():
            raise
        logger.warning(
            "Не удалось отправить изображение публикации draft=%s; отправляю текст",
            draft.id,
            exc_info=True,
        )
    except Exception:
        if not draft.text.strip():
            raise
        logger.warning(
            "Не удалось отправить изображение публикации draft=%s; отправляю текст",
            draft.id,
            exc_info=True,
        )

    return await _send_with_retry(
        lambda: bot.send_message(chat_id, html_text, parse_mode="HTML")
    )


async def _notify_chat(ctx: dict, chat_id: int, text: str) -> None:
    try:
        await ctx["bot"].send_message(chat_id, text)
    except Exception:
        logger.exception("Не удалось отправить уведомление chat=%s", chat_id)


async def publish_draft(ctx: dict, draft_id: int) -> None:
    session_factory = ctx["session_factory"]
    async with session_factory() as session:
        draft_context = await repos.get_draft_context(session, draft_id)
        if draft_context is None:
            logger.warning("черновик %s не найден", draft_id)
            return

        draft = draft_context["draft"]
        channel = draft_context["channel"]
        owner_chat_id = draft_context["owner_chat_id"]

        if draft.status == "published":
            logger.info("черновик %s уже опубликован", draft_id)
            return
        if draft.status != "approved":
            logger.info("черновик %s не одобрен", draft_id)
            return
        if channel.status != "active":
            logger.info("канал %s неактивен", channel.id)
            return

        publication = await repos.get_publication_by_draft(session, draft_id)
        if publication is not None and publication.status == "sent":
            return
        if publication is not None and publication.status == "sending":
            logger.info("публикация черновика %s уже в процессе", draft_id)
            return

        publication_id = await repos.create_publication_sending(
            session,
            draft_id,
            channel.id,
        )
        await session.commit()

        has_image = bool(draft.image_file_id or draft.image_url)
        if has_image and utf16_len(draft.text) <= 1024:
            html_text = render_post_html(draft.text, None, limit=1024)
            mode = "photo"
        else:
            html_text = render_post_html(draft.text, None, limit=4096)
            mode = "text"

        try:
            message = await _send_post(ctx, draft, channel, html_text, mode)
        except (TelegramForbiddenError, TelegramBadRequest) as exc:
            channel_status = _access_channel_status(exc)
            if channel_status is None:
                await repos.mark_publication_failed(session, publication_id, str(exc))
                await session.commit()
                logger.exception("publication failed draft=%s", draft_id)
                return

            await repos.mark_publication_failed(session, publication_id, str(exc))
            channel.status = channel_status
            await repos.set_job_status(session, channel.id, status="paused")
            await session.commit()
            if owner_chat_id:
                await _notify_chat(
                    ctx,
                    owner_chat_id,
                    f"⚠️ Потерян доступ к каналу «{channel.title or channel.username or channel.id}». "
                    "Проверьте права бота и подключение канала.",
                )
            logger.warning(
                "публикация draft=%s остановлена: канал недоступен (%s)",
                draft_id,
                exc,
            )
            return
        except Exception as exc:
            await repos.mark_publication_failed(
                session,
                publication_id,
                str(exc)[:512],
            )
            await session.commit()
            logger.exception("publication failed draft=%s", draft_id)
            return

        await repos.mark_publication_sent(session, publication_id, message.message_id)
        await repos.set_draft_status(session, draft_id, "published")
        notification_chat_ids = await repos.list_publication_notification_chats(
            session,
            channel.id,
            author_client_id=draft.created_by_client_id,
            include_author=draft.source == "manual",
        )
        await session.commit()

        channel_label = channel.title or channel.username or f"ID {channel.id}"
        if channel.username:
            username = channel.username.lstrip("@")
            post_url = f"https://t.me/{username}/{message.message_id}"
        else:
            telegram_channel_id = str(channel.tg_channel_id)
            internal_channel_id = telegram_channel_id.removeprefix("-100")
            post_url = f"https://t.me/c/{internal_channel_id}/{message.message_id}"
        notification = (
            f"✅ Опубликовано в канале «{channel_label}»\n{post_url}"
        )
        for chat_id in notification_chat_ids:
            await _notify_chat(ctx, chat_id, notification)

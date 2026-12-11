import asyncio
import logging
from collections import Counter

from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)

from aiogram.types import InputMediaPhoto, LinkPreviewOptions

from bot.previews import fanout_draft_preview
from bot.render import render_post_html, utf16_len
from db import models as m
from db import repos
from db.session import utcnow
from text.links import contains_bare_url


logger = logging.getLogger(__name__)

MAX_SEND_RETRIES = 3
RETRY_BACKOFF_SEC = (30, 120, 600)
MAX_CAPTION_CHARS = 1024
MAX_TEXT_CHARS = 4096
NO_LINK_PREVIEW = LinkPreviewOptions(is_disabled=True)
PUBLICATION_METRICS: Counter[str] = Counter()


def _is_image_url_fetch_error(exc: Exception) -> bool:
    return (
        isinstance(exc, TelegramBadRequest)
        and "failed to get http url content" in str(exc).lower()
    )


def _record_image_url_fetch_failure() -> int:
    PUBLICATION_METRICS["image_url_fetch_failed"] += 1
    return PUBLICATION_METRICS["image_url_fetch_failed"]


async def _send_with_retry(send):
    attempt = 0
    while True:
        try:
            return await send()
        except TelegramRetryAfter as exc:
            if attempt >= MAX_SEND_RETRIES:
                raise
            await asyncio.sleep(exc.retry_after)
            attempt += 1
        except (TelegramNetworkError, TelegramServerError):
            if attempt >= MAX_SEND_RETRIES:
                raise
            delay = RETRY_BACKOFF_SEC[min(attempt, len(RETRY_BACKOFF_SEC) - 1)]
            await asyncio.sleep(delay)
            attempt += 1


def _access_channel_status(exc: Exception) -> str | None:
    error_text = str(exc).lower()
    if "chat not found" in error_text:
        return "deleted"
    if isinstance(exc, TelegramForbiddenError) or "not enough rights" in error_text:
        return "paused_no_rights"
    return None


def _draft_images(draft) -> list[str]:
    file_ids = draft.image_file_ids or ([draft.image_file_id] if draft.image_file_id else [])
    image_urls = draft.image_urls or ([draft.image_url] if draft.image_url else [])
    return list(dict.fromkeys([*file_ids, *image_urls]))


async def _cache_uploaded_photos(session, urls: list[str], messages) -> None:
    for url, message in zip(urls, messages):
        if not isinstance(url, str) or not url.startswith("http"):
            continue
        photo = getattr(message, "photo", None)
        if not photo:
            continue
        try:
            file_id = photo[-1].file_id
        except (AttributeError, IndexError):
            continue
        await repos.store_image_file_id(session, url, file_id)


async def _send_post(
    ctx: dict,
    draft,
    channel,
    html_text: str,
    mode: str,
    session=None,
):
    bot = ctx["bot"]
    chat_id = channel.tg_channel_id
    images = _draft_images(draft)
    if not images:
        return await _send_with_retry(
            lambda: bot.send_message(
                chat_id,
                html_text,
                parse_mode="HTML",
                link_preview_options=NO_LINK_PREVIEW,
            )
        )

    original_images = list(images)
    if session is not None:
        cached = await repos.get_cached_file_ids(
            session,
            [url for url in images if isinstance(url, str) and url.startswith("http")],
        )
        # End the read transaction before Telegram network calls.
        await session.commit()
        images = [cached.get(url, url) for url in images]

    caption = (
        html_text
        if utf16_len(html_text) <= MAX_CAPTION_CHARS
        else None
    )
    first_message = None
    try:
        if caption is None and html_text:
            first_message = await _send_with_retry(
                lambda: bot.send_message(
                    chat_id,
                    html_text,
                    parse_mode="HTML",
                    link_preview_options=NO_LINK_PREVIEW,
                )
            )

        for offset in range(0, len(images), 10):
            batch = images[offset : offset + 10]
            original_batch = original_images[offset : offset + 10]
            batch_caption = caption if offset == 0 else None
            if len(batch) == 1:
                sent = [
                    await _send_with_retry(
                        lambda: bot.send_photo(
                            chat_id,
                            photo=batch[0],
                            caption=batch_caption,
                            parse_mode="HTML" if batch_caption else None,
                        )
                    )
                ]
            else:
                media = [
                    InputMediaPhoto(
                        media=image,
                        caption=batch_caption if index == 0 else None,
                        parse_mode="HTML" if index == 0 and batch_caption else None,
                    )
                    for index, image in enumerate(batch)
                ]
                sent = await _send_with_retry(
                    lambda: bot.send_media_group(chat_id, media=media)
                )
            if session is not None:
                await _cache_uploaded_photos(session, original_batch, sent)
            if first_message is None:
                first_message = sent[0]
        return first_message
    except TelegramRetryAfter:
        raise
    except (TelegramForbiddenError, TelegramBadRequest) as exc:
        if _access_channel_status(exc) is not None or not draft.text.strip():
            raise
        if _is_image_url_fetch_error(exc):
            failures = _record_image_url_fetch_failure()
            logger.warning(
                "Не удалось отправить изображения публикации draft=%s: "
                "Telegram не смог получить изображение по URL; "
                "image_url_fetch_failures_total=%s; отправляю текст",
                draft.id,
                failures,
            )
        else:
            logger.warning(
                "Не удалось отправить изображения публикации draft=%s; отправляю текст",
                draft.id,
                exc_info=True,
            )
    except Exception:
        if not draft.text.strip():
            raise
        logger.warning(
            "Не удалось отправить изображения публикации draft=%s; отправляю текст",
            draft.id,
            exc_info=True,
        )

    if first_message is not None:
        return first_message
    return await _send_with_retry(
        lambda: bot.send_message(
            chat_id,
            html_text,
            parse_mode="HTML",
            link_preview_options=NO_LINK_PREVIEW,
        )
    )


async def _mark_bot_blocked(ctx: dict, chat_id: int) -> None:
    session_factory = ctx["session_factory"]
    async with session_factory() as session:
        await repos.mark_client_blocked(session, chat_id)
        await session.commit()


async def _notify_chat(ctx: dict, chat_id: int, text: str) -> None:
    try:
        await ctx["bot"].send_message(chat_id, text)
    except TelegramForbiddenError:
        logger.warning("Бот заблокирован пользователем chat=%s", chat_id)
        try:
            await _mark_bot_blocked(ctx, chat_id)
        except Exception:
            logger.exception("Не удалось пометить is_bot_blocked chat=%s", chat_id)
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
        owner_client_id = draft_context["owner_client_id"]

        if draft.status == "published":
            logger.info("черновик %s уже опубликован", draft_id)
            return
        if draft.status != "approved":
            logger.info("черновик %s не одобрен", draft_id)
            return
        if channel.status != "active":
            logger.info("канал %s неактивен", channel.id)
            return

        generation_meta = (
            dict(draft.generation_meta)
            if isinstance(draft.generation_meta, dict)
            else {}
        )
        if (
            generation_meta.get("auto_approved")
            and contains_bare_url(draft.text)
        ):
            generation_meta["auto_approved"] = False
            reset = await repos.reset_draft_for_review(
                session,
                draft_id,
                generation_meta=generation_meta,
            )
            await session.commit()
            if not reset:
                logger.info(
                    "черновик %s уже обработан, авто-публикация с ссылкой отменена",
                    draft_id,
                )
                return
            logger.warning(
                "авто-публикация draft=%s остановлена: в тексте голая ссылка; "
                "черновик переведён в ручное согласование",
                draft_id,
            )
            channel_title = (
                channel.title or channel.username or str(channel.id)
            )
            try:
                await fanout_draft_preview(
                    ctx["bot"],
                    session,
                    draft_id,
                    draft.text,
                    draft.version,
                    channel_title,
                )
                await session.commit()
            except Exception:
                logger.exception(
                    "не удалось отправить превью ручного согласования draft=%s",
                    draft_id,
                )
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

        has_image = bool(_draft_images(draft))
        if has_image:
            html_text = render_post_html(
                draft.text,
                limit=MAX_TEXT_CHARS,
                source_links=draft.source_links,
            )
            mode = (
                "photo"
                if utf16_len(html_text) <= MAX_CAPTION_CHARS
                else "text"
            )
        else:
            html_text = render_post_html(
                draft.text,
                limit=MAX_TEXT_CHARS,
                source_links=draft.source_links,
            )
            mode = "text"

        try:
            message = await _send_post(
                ctx, draft, channel, html_text, mode, session=session
            )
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
            if owner_client_id is not None:
                session.add(
                    m.NotificationLog(
                        client_id=owner_client_id,
                        channel_id=channel.id,
                        kind=(
                            "channel_deleted"
                            if channel_status == "deleted"
                            else "rights_lost"
                        ),
                        payload={"draft_id": draft_id, "error": str(exc)[:512]},
                        created_at=utcnow(),
                    )
                )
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
        if owner_client_id is not None:
            session.add(
                m.NotificationLog(
                    client_id=owner_client_id,
                    channel_id=channel.id,
                    kind="published",
                    payload={"draft_id": draft_id, "message_id": message.message_id},
                    created_at=utcnow(),
                )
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

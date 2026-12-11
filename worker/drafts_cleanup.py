import asyncio
import logging
from datetime import timedelta

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from sqlalchemy import delete, func, select

from db import models as m
from db import repos
from db.session import utcnow
from notifications import notify_operator


logger = logging.getLogger(__name__)

PENDING_DRAFTS_ALERT_THRESHOLD = 200
PENDING_DRAFTS_ALERT_TTL_SEC = 6 * 60 * 60


def _pending_alert_key(channel_id: int) -> str:
    return f"alert:pending_drafts:{channel_id}"


def _sending_publication_exists():
    return (
        select(m.Publication.id)
        .where(
            m.Publication.draft_id == m.Draft.id,
            m.Publication.status == "sending",
        )
        .correlate(m.Draft)
        .exists()
    )


async def _collect_draft_ids(session) -> list[int]:
    now = utcnow()
    published_cutoff = now - timedelta(hours=repos.PUBLISHED_DRAFT_TTL_HOURS)
    old_cutoff = now - timedelta(hours=repos.DRAFT_TTL_HOURS)

    published = await session.scalars(
        select(m.Draft.id)
        .outerjoin(m.Publication, m.Publication.draft_id == m.Draft.id)
        .where(
            m.Draft.status == "published",
            ~_sending_publication_exists(),
            func.coalesce(
                m.Publication.published_at,
                m.Draft.decided_at,
                m.Draft.updated_at,
                m.Draft.created_at,
            )
            < published_cutoff,
        )
        .order_by(m.Draft.id.asc())
        .limit(repos.DRAFTS_CLEANUP_BATCH)
    )
    published_ids = list(published.all())

    old = await session.scalars(
        select(m.Draft.id)
        .where(
            m.Draft.status != "published",
            ~_sending_publication_exists(),
            m.Draft.created_at < old_cutoff,
        )
        .order_by(m.Draft.created_at.asc(), m.Draft.id.asc())
        .limit(repos.DRAFTS_CLEANUP_BATCH)
    )
    old_ids = list(old.all())

    combined = list(dict.fromkeys([*published_ids, *old_ids]))
    return combined[: repos.DRAFTS_CLEANUP_BATCH]


async def _collect_pending_counts(session) -> dict[int, int]:
    rows = await session.execute(
        select(m.Draft.channel_id, func.count(m.Draft.id))
        .where(
            m.Draft.status == "pending",
            ~_sending_publication_exists(),
        )
        .group_by(m.Draft.channel_id)
    )
    return {
        int(channel_id): int(pending_count or 0)
        for channel_id, pending_count in rows
    }


async def _alert_pending_overflow(
    ctx: dict,
    pending_counts: dict[int, int],
) -> None:
    over_limit = [
        (channel_id, count)
        for channel_id, count in pending_counts.items()
        if count > PENDING_DRAFTS_ALERT_THRESHOLD
    ]
    if not over_limit:
        return

    bot = ctx.get("bot")
    if bot is None:
        logger.warning(
            "pending drafts over threshold, but bot is unavailable: %s",
            over_limit,
        )
        return

    redis = ctx.get("redis")
    for channel_id, count in over_limit:
        if redis is not None:
            try:
                allowed = await redis.set(
                    _pending_alert_key(channel_id),
                    "1",
                    nx=True,
                    ex=PENDING_DRAFTS_ALERT_TTL_SEC,
                )
            except Exception:
                logger.exception(
                    "Не удалось поставить cooldown алерта очереди channel=%s",
                    channel_id,
                )
                allowed = True
            if not allowed:
                continue

        try:
            await notify_operator(
                bot,
                f"⚠️ Канал {channel_id}: на согласовании {count} черновиков "
                f"(порог {PENDING_DRAFTS_ALERT_THRESHOLD}). "
                "Автоматического удаления нет — проверьте очередь.",
            )
        except Exception:
            logger.exception(
                "Не удалось отправить алерт переполнения очереди channel=%s",
                channel_id,
            )


async def _delete_previews(bot: Bot | None, previews: list[tuple[int, int]]) -> int:
    if bot is None or not previews:
        return 0

    semaphore = asyncio.Semaphore(5)
    deleted = 0

    async def delete_one(chat_id: int, message_id: int) -> None:
        nonlocal deleted
        async with semaphore:
            try:
                await bot.delete_message(
                    chat_id=chat_id,
                    message_id=message_id,
                )
                deleted += 1
            except TelegramAPIError:
                logger.warning(
                    "Не удалось удалить превью chat=%s message=%s",
                    chat_id,
                    message_id,
                    exc_info=True,
                )
            except Exception:
                logger.warning(
                    "Ошибка удаления превью chat=%s message=%s",
                    chat_id,
                    message_id,
                    exc_info=True,
                )

    await asyncio.gather(
        *(delete_one(chat_id, message_id) for chat_id, message_id in previews)
    )
    return deleted


async def cleanup_drafts(ctx: dict) -> None:
    session_factory = ctx["session_factory"]
    bot = ctx.get("bot")

    async with session_factory() as session:
        draft_ids = await _collect_draft_ids(session)
        previews = []
        if draft_ids:
            previews = list(
                (
                    await session.execute(
                        select(
                            m.DraftPreview.chat_id,
                            m.DraftPreview.message_id,
                        )
                        .where(m.DraftPreview.draft_id.in_(draft_ids))
                    )
                ).all()
            )

    if draft_ids:
        deleted_previews = await _delete_previews(bot, previews)

        async with session_factory() as session:
            publications = await session.execute(
                delete(m.Publication).where(
                    m.Publication.draft_id.in_(draft_ids),
                    m.Publication.status != "sending",
                )
            )
            result = await session.execute(
                delete(m.Draft).where(m.Draft.id.in_(draft_ids))
            )
            deleted_drafts = result.rowcount or 0
            await session.commit()

        logger.info(
            "Drafts cleanup: drafts=%s previews=%s messages=%s publications=%s",
            deleted_drafts,
            len(previews),
            deleted_previews,
            publications.rowcount or 0,
        )

    async with session_factory() as session:
        pending_counts = await _collect_pending_counts(session)
    await _alert_pending_overflow(ctx, pending_counts)

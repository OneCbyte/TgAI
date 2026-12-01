import asyncio
import logging
from datetime import timedelta

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from sqlalchemy import delete, func, select

from db import models as m
from db import repos
from db.session import utcnow


logger = logging.getLogger(__name__)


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

    limit_rows = await session.execute(
        select(m.ChannelSetting.channel_id, m.ChannelSetting.drafts_limit)
    )
    limits = dict(limit_rows.all())
    pending_rows = await session.execute(
        select(m.Draft.channel_id, func.count(m.Draft.id))
        .where(
            m.Draft.status == "pending",
            ~_sending_publication_exists(),
        )
        .group_by(m.Draft.channel_id)
    )
    excess_ids: list[int] = []
    for channel_id, pending_count in pending_rows:
        limit = int(limits.get(channel_id) or 50)
        excess = int(pending_count or 0) - limit
        if excess <= 0:
            continue
        ids = await session.scalars(
            select(m.Draft.id)
            .where(
                m.Draft.channel_id == channel_id,
                m.Draft.status == "pending",
                ~_sending_publication_exists(),
            )
            .order_by(m.Draft.created_at.asc(), m.Draft.id.asc())
        )
        excess_ids.extend(list(ids.all())[:excess])

    combined = list(
        dict.fromkeys([*published_ids, *old_ids, *excess_ids])
    )
    return combined[: repos.DRAFTS_CLEANUP_BATCH]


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
        if not draft_ids:
            return
        previews = list(
            (
                await session.execute(
                    select(m.DraftPreview.chat_id, m.DraftPreview.message_id)
                    .where(m.DraftPreview.draft_id.in_(draft_ids))
                )
            ).all()
        )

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

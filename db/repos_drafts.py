from datetime import datetime, timedelta
import hashlib
from typing import Any

from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from db import models as m
from db.repos_content import mark_group_consumed
from db.repos_core import (
    DraftLimitExceeded,
    _owner_member_rank_subquery,
    resolve_timezone_name,
)
from db.session import utcnow


async def create_draft(
    session: AsyncSession,
    channel_id: int,
    grouped_news_id: int | None,
    text: str,
    image_url: str | None = None,
    image_file_id: str | None = None,
    created_by_client_id: int | None = None,
    source: str = "generated",
    image_urls: list[str] | None = None,
    image_file_ids: list[str] | None = None,
    source_links: list[dict] | None = None,
    generation_meta: dict | None = None,
    consumption_kind: str = "draft",
) -> int:
    drafts_limit = await session.scalar(
        select(m.ChannelSetting.drafts_limit)
        .where(m.ChannelSetting.channel_id == channel_id)
        .with_for_update()
    )
    if drafts_limit is None:
        # Serialize inserts for channels without a settings row as well.
        await session.scalar(
            select(m.Channel.id)
            .where(m.Channel.id == channel_id)
            .with_for_update()
        )
        drafts_limit = 50

    pending_count = await session.scalar(
        select(func.count(m.Draft.id))
        .where(
            m.Draft.channel_id == channel_id,
            m.Draft.status == "pending",
        )
        .with_for_update()
    )
    if (pending_count or 0) >= drafts_limit:
        raise DraftLimitExceeded(f"Pending draft limit reached for channel {channel_id}")

    normalized_image_urls = list(dict.fromkeys(image_urls or []))
    if image_url and image_url not in normalized_image_urls:
        normalized_image_urls.insert(0, image_url)
    normalized_image_file_ids = list(dict.fromkeys(image_file_ids or []))
    if image_file_id and image_file_id not in normalized_image_file_ids:
        normalized_image_file_ids.insert(0, image_file_id)

    draft = m.Draft(
        channel_id=channel_id,
        grouped_news_id=grouped_news_id,
        version=1,
        text=text,
        source_links=source_links,
        generation_meta=generation_meta,
        image_url=normalized_image_urls[0] if normalized_image_urls else None,
        image_urls=normalized_image_urls or None,
        image_file_id=normalized_image_file_ids[0] if normalized_image_file_ids else None,
        image_file_ids=normalized_image_file_ids or None,
        created_by_client_id=created_by_client_id,
        source=source,
        status="pending",
    )
    session.add(draft)
    await session.flush()
    if grouped_news_id is not None:
        await mark_group_consumed(
            session,
            channel_id=channel_id,
            grouped_news_id=grouped_news_id,
            kind=consumption_kind,
        )
    return draft.id


async def get_draft(
    session: AsyncSession,
    draft_id: int,
) -> m.Draft | None:
    return await session.scalar(
        select(m.Draft).where(m.Draft.id == draft_id)
    )


async def get_draft_context(
    session: AsyncSession,
    draft_id: int,
) -> dict | None:
    owner_rank = _owner_member_rank_subquery()
    owner_member = aliased(m.ChannelMember)
    statement = (
        select(m.Draft, m.Channel, m.Client)
        .join(m.Channel, m.Channel.id == m.Draft.channel_id)
        .outerjoin(owner_rank, owner_rank.c.channel_id == m.Channel.id)
        .outerjoin(owner_member, owner_member.id == owner_rank.c.member_id)
        .outerjoin(m.Client, m.Client.id == owner_member.client_id)
        .where(m.Draft.id == draft_id)
    )
    row = (await session.execute(statement)).first()
    if row is None:
        return None

    draft, channel, client = row
    return {
        "draft": draft,
        "channel": channel,
        "owner_client_id": client.id if client is not None else None,
        "owner_tg_user_id": client.tg_user_id if client is not None else None,
        "owner_chat_id": client.tg_chat_id if client is not None else None,
    }


async def get_draft_preview(
    session: AsyncSession,
    draft_id: int,
    client_id: int,
) -> m.DraftPreview | None:
    return await session.scalar(
        select(m.DraftPreview).where(
            m.DraftPreview.draft_id == draft_id,
            m.DraftPreview.client_id == client_id,
        )
    )


async def upsert_draft_preview(
    session: AsyncSession,
    draft_id: int,
    client_id: int,
    chat_id: int,
    message_id: int,
) -> None:
    statement = mysql_insert(m.DraftPreview).values(
        draft_id=draft_id,
        client_id=client_id,
        chat_id=chat_id,
        message_id=message_id,
        is_current=1,
    )
    await session.execute(
        statement.on_duplicate_key_update(
            chat_id=statement.inserted.chat_id,
            message_id=statement.inserted.message_id,
            is_current=1,
        )
    )


async def list_draft_previews(
    session: AsyncSession,
    draft_id: int,
) -> list[m.DraftPreview]:
    result = await session.scalars(
        select(m.DraftPreview)
        .where(m.DraftPreview.draft_id == draft_id)
        .order_by(m.DraftPreview.id)
    )
    return list(result.all())


async def mark_previews_stale(
    session: AsyncSession,
    draft_id: int,
) -> None:
    await session.execute(
        update(m.DraftPreview)
        .where(
            m.DraftPreview.draft_id == draft_id,
            m.DraftPreview.is_current == 1,
        )
        .values(is_current=0)
    )






async def approve_draft_cas(
    session: AsyncSession,
    draft_id: int,
    client_id: int,
) -> bool:
    now = utcnow()
    result = await session.execute(
        update(m.Draft)
        .where(m.Draft.id == draft_id, m.Draft.status == "pending")
        .values(
            status="approved",
            decided_by_client_id=client_id,
            decided_at=now,
        )
    )
    return result.rowcount == 1


async def reject_draft_cas(
    session: AsyncSession,
    draft_id: int,
    client_id: int,
) -> bool:
    now = utcnow()
    result = await session.execute(
        update(m.Draft)
        .where(m.Draft.id == draft_id, m.Draft.status == "pending")
        .values(
            status="rejected",
            decided_by_client_id=client_id,
            decided_at=now,
        )
    )
    return result.rowcount == 1


async def update_draft_cas(
    session: AsyncSession,
    draft_id: int,
    text: str | None = None,
    image_file_id: str | None = None,
    image_file_ids: list[str] | None = None,
    image_urls: list[str] | None = None,
    generation_meta: dict | None = None,
) -> bool:
    values: dict[str, Any] = {
        "version": m.Draft.version + 1,
        "updated_at": utcnow(),
    }
    if text is not None:
        values["text"] = text
    if generation_meta is not None:
        values["generation_meta"] = generation_meta
    if image_file_ids is not None:
        normalized_file_ids = list(dict.fromkeys(image_file_ids))
        values["image_file_ids"] = normalized_file_ids or None
        values["image_file_id"] = normalized_file_ids[0] if normalized_file_ids else None
    elif image_file_id is not None:
        values["image_file_id"] = image_file_id
        values["image_file_ids"] = [image_file_id]
    if image_urls is not None:
        normalized_urls = list(dict.fromkeys(image_urls))
        values["image_urls"] = normalized_urls or None
        values["image_url"] = normalized_urls[0] if normalized_urls else None

    result = await session.execute(
        update(m.Draft)
        .where(m.Draft.id == draft_id, m.Draft.status == "pending")
        .values(**values)
    )
    return result.rowcount == 1


async def reset_draft_for_review(
    session: AsyncSession,
    draft_id: int,
    generation_meta: dict | None = None,
) -> bool:
    values: dict[str, Any] = {
        "status": "pending",
        "decided_at": None,
        "decided_by_client_id": None,
        "updated_at": utcnow(),
    }
    if generation_meta is not None:
        values["generation_meta"] = generation_meta
    result = await session.execute(
        update(m.Draft)
        .where(m.Draft.id == draft_id, m.Draft.status == "approved")
        .values(**values)
    )
    return result.rowcount == 1


async def set_draft_status(
    session: AsyncSession,
    draft_id: int,
    status: str,
    decided_by_client_id: int | None = None,
) -> None:
    values: dict[str, Any] = {"status": status}
    if status in {"approved", "rejected", "published"}:
        values["decided_at"] = utcnow()
        if decided_by_client_id is not None:
            values["decided_by_client_id"] = decided_by_client_id

    await session.execute(
        update(m.Draft).where(m.Draft.id == draft_id).values(**values)
    )


async def get_publication_by_draft(
    session: AsyncSession,
    draft_id: int,
) -> m.Publication | None:
    return await session.scalar(
        select(m.Publication).where(m.Publication.draft_id == draft_id)
    )


async def mark_publication_failed(
    session: AsyncSession,
    publication_id: int,
    error: str,
) -> None:
    await session.execute(
        update(m.Publication)
        .where(m.Publication.id == publication_id)
        .values(status="failed", error=error[:512])
    )


async def create_publication_sending(
    session: AsyncSession,
    draft_id: int,
    channel_id: int,
) -> int:
    existing = await get_publication_by_draft(session, draft_id)
    if existing is not None:
        if existing.status == "failed":
            await session.execute(
                update(m.Publication)
                .where(m.Publication.id == existing.id)
                .values(status="sending", error=None)
            )
        return existing.id

    publication = m.Publication(
        draft_id=draft_id,
        channel_id=channel_id,
        status="sending",
    )
    session.add(publication)
    await session.flush()
    return publication.id


async def mark_publication_sent(
    session: AsyncSession,
    publication_id: int,
    tg_message_id: int,
) -> None:
    publication = await session.scalar(
        select(m.Publication)
        .where(m.Publication.id == publication_id)
        .with_for_update()
    )
    if publication is None or publication.status == "sent":
        return

    published_at = utcnow()
    result = await session.execute(
        update(m.Publication)
        .where(m.Publication.id == publication_id, m.Publication.status != "sent")
        .values(
            status="sent",
            tg_message_id=tg_message_id,
            published_at=published_at,
        )
    )
    if result.rowcount != 1:
        return

    await session.execute(
        update(m.Channel)
        .where(m.Channel.id == publication.channel_id)
        .values(posts_count=m.Channel.posts_count + 1)
    )


async def fail_stale_publications(
    session: AsyncSession,
    older_than_minutes: int = 15,
) -> list[dict]:
    cutoff = utcnow() - timedelta(minutes=older_than_minutes)
    owner_rank = _owner_member_rank_subquery()
    owner_member = aliased(m.ChannelMember)
    result = await session.execute(
        select(
            m.Publication.id,
            m.Publication.draft_id,
            m.Publication.channel_id,
            m.Client.id.label("owner_client_id"),
            m.Client.tg_chat_id.label("owner_chat_id"),
        )
        .join(m.Channel, m.Channel.id == m.Publication.channel_id)
        .outerjoin(owner_rank, owner_rank.c.channel_id == m.Channel.id)
        .outerjoin(owner_member, owner_member.id == owner_rank.c.member_id)
        .outerjoin(m.Client, m.Client.id == owner_member.client_id)
        .where(
            m.Publication.status == "sending",
            m.Publication.created_at < cutoff,
        )
        .with_for_update()
    )
    rows = [dict(row._mapping) for row in result.all()]
    if not rows:
        return []

    publication_ids = [row["id"] for row in rows]
    await session.execute(
        update(m.Publication)
        .where(
            m.Publication.id.in_(publication_ids),
            m.Publication.status == "sending",
        )
        .values(status="failed", error="stale sending")
    )
    return rows


def _image_url_hash(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


async def get_cached_file_ids(
    session: AsyncSession,
    urls: list[str],
) -> dict[str, str]:
    if not urls:
        return {}
    url_hashes = {_image_url_hash(url): url for url in urls}
    result = await session.execute(
        select(m.ImageCache.url, m.ImageCache.tg_file_id).where(
            m.ImageCache.url_hash.in_(list(url_hashes))
        )
    )
    return {
        url: tg_file_id
        for url, tg_file_id in result.all()
        if url in urls
    }


async def store_image_file_id(
    session: AsyncSession,
    url: str,
    tg_file_id: str,
) -> None:
    statement = mysql_insert(m.ImageCache).values(
        url_hash=_image_url_hash(url),
        url=url,
        tg_file_id=tg_file_id,
    )
    statement = statement.on_duplicate_key_update(
        url=statement.inserted.url,
        tg_file_id=statement.inserted.tg_file_id,
        updated_at=utcnow(),
    )
    await session.execute(statement)


async def upsert_job(
    session: AsyncSession,
    channel_id: int,
    status: str = "scheduled",
) -> int:
    statement = mysql_insert(m.Job).values(
        channel_id=channel_id,
        status=status,
    )
    statement = statement.on_duplicate_key_update(
        status=statement.inserted.status,
        updated_at=utcnow(),
    )
    await session.execute(statement)

    job_id = await session.scalar(select(m.Job.id).where(m.Job.channel_id == channel_id))
    if job_id is None:
        raise RuntimeError("Job upsert completed without returning a job id")
    return job_id


async def get_channel_generation_info(
    session: AsyncSession,
    channel_id: int,
) -> dict | None:
    owner_rank = _owner_member_rank_subquery()
    owner_member = aliased(m.ChannelMember)
    result = await session.execute(
        select(
            m.Channel.id.label("channel_id"),
            m.ChannelSetting.generate_interval_sec,
            m.ChannelSetting.generate_batch_size,
            m.ChannelSetting.drafts_limit,
            m.ChannelSetting.mode,
            m.ChannelSetting.quiet_enabled,
            m.ChannelSetting.quiet_from,
            m.ChannelSetting.quiet_to,
            m.ChannelSetting.show_source_links,
            m.ChannelSetting.sleep_enabled,
            m.ChannelSetting.post_length,
            m.ChannelSetting.post_length_custom,
            m.Channel.timezone.label("channel_timezone"),
            m.Client.timezone.label("client_timezone"),
        )
        .select_from(m.Channel)
        .join(owner_rank, owner_rank.c.channel_id == m.Channel.id)
        .join(owner_member, owner_member.id == owner_rank.c.member_id)
        .join(m.Client, m.Client.id == owner_member.client_id)
        .join(m.ChannelSetting, m.ChannelSetting.channel_id == m.Channel.id)
        .where(
            m.Channel.id == channel_id,
            m.Channel.status == "active",
        )
    )
    row = result.first()
    if row is None:
        return None
    info = dict(row._mapping)
    info["timezone"] = resolve_timezone_name(
        info.pop("channel_timezone"),
        info.pop("client_timezone"),
    )
    return info


async def get_channels_due_for_generation(
    session: AsyncSession,
) -> list[dict]:
    now = utcnow()
    owner_rank = _owner_member_rank_subquery()
    owner_member = aliased(m.ChannelMember)
    result = await session.execute(
        select(
            m.Channel.id.label("channel_id"),
            m.ChannelSetting.generate_interval_sec,
            m.ChannelSetting.generate_batch_size,
            m.ChannelSetting.drafts_limit,
            m.ChannelSetting.mode,
            m.ChannelSetting.quiet_enabled,
            m.ChannelSetting.quiet_from,
            m.ChannelSetting.quiet_to,
            m.ChannelSetting.show_source_links,
            m.ChannelSetting.sleep_enabled,
            m.ChannelSetting.post_length,
            m.ChannelSetting.post_length_custom,
            m.Channel.timezone.label("channel_timezone"),
            m.Client.timezone.label("client_timezone"),
        )
        .select_from(m.Channel)
        .join(owner_rank, owner_rank.c.channel_id == m.Channel.id)
        .join(owner_member, owner_member.id == owner_rank.c.member_id)
        .join(m.Client, m.Client.id == owner_member.client_id)
        .join(m.Job, m.Job.channel_id == m.Channel.id)
        .join(m.ChannelSetting, m.ChannelSetting.channel_id == m.Channel.id)
        .where(
            m.Channel.status == "active",
            m.ChannelSetting.sleep_enabled == 0,
            m.Job.status == "scheduled",
            or_(m.Job.next_run_at.is_(None), m.Job.next_run_at <= now),
        )
    )
    rows = []
    for row in result.all():
        info = dict(row._mapping)
        info["timezone"] = resolve_timezone_name(
            info.pop("channel_timezone"),
            info.pop("client_timezone"),
        )
        rows.append(info)
    return rows


async def set_job_status(
    session: AsyncSession,
    channel_id: int,
    status: str,
    last_error: str | None = None,
    next_run_at: datetime | None = None,
    last_run_at: datetime | None = None,
    consecutive_failures: int | None = None,
    error_notified_at: datetime | None = None,
    reset_incident: bool = False,
) -> None:
    values: dict[str, Any] = {
        "channel_id": channel_id,
        "status": status,
    }
    optional_values = {
        "last_error": last_error,
        "next_run_at": next_run_at,
        "last_run_at": last_run_at,
        "consecutive_failures": consecutive_failures,
        "error_notified_at": error_notified_at,
    }
    values.update(
        {key: value for key, value in optional_values.items() if value is not None}
    )
    if reset_incident:
        values["consecutive_failures"] = 0
        values["last_error"] = None
        values["error_notified_at"] = None

    statement = mysql_insert(m.Job).values(**values)
    update_values = {
        key: statement.inserted[key] for key in values if key != "channel_id"
    }
    update_values["updated_at"] = utcnow()
    await session.execute(statement.on_duplicate_key_update(**update_values))


async def backfill_jobs(session: AsyncSession) -> int:
    result = await session.execute(
        select(m.Channel.id).where(
            m.Channel.status == "active",
            ~exists(select(m.Job.id).where(m.Job.channel_id == m.Channel.id)),
        )
    )
    channel_ids = [row[0] for row in result.all()]
    for channel_id in channel_ids:
        await upsert_job(session, channel_id, status="scheduled")
    return len(channel_ids)



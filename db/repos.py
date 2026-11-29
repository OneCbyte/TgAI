from datetime import datetime, time, timedelta
from typing import Any

from sqlalchemy import delete, func, literal_column, or_, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.ext.asyncio import AsyncSession

from contracts.news import NewsItem, NewsSource
from db import models as m
from db.session import utcnow


class ChannelAlreadyBound(Exception):
    pass


class DraftLimitExceeded(Exception):
    pass


async def upsert_client(
    session: AsyncSession,
    tg_user_id: int,
    tg_chat_id: int,
    username: str | None = None,
    first_name: str | None = None,
) -> int:
    statement = mysql_insert(m.Client).values(
        tg_user_id=tg_user_id,
        tg_chat_id=tg_chat_id,
        username=username,
        first_name=first_name,
    )
    statement = statement.on_duplicate_key_update(
        tg_chat_id=statement.inserted.tg_chat_id,
        username=statement.inserted.username,
        first_name=statement.inserted.first_name,
        updated_at=utcnow(),
    )
    await session.execute(statement)

    client_id = await session.scalar(
        select(m.Client.id).where(m.Client.tg_user_id == tg_user_id)
    )
    if client_id is None:
        raise RuntimeError("Client upsert completed without returning a client id")
    return client_id


async def get_channel_by_tg_id(
    session: AsyncSession,
    tg_channel_id: int,
) -> m.Channel | None:
    return await session.scalar(
        select(m.Channel).where(m.Channel.tg_channel_id == tg_channel_id)
    )


async def get_channel_by_client_id(
    session: AsyncSession,
    client_id: int,
) -> m.Channel | None:
    return await session.scalar(
        select(m.Channel)
        .where(m.Channel.client_id == client_id)
        .order_by(m.Channel.id)
        .limit(1)
    )


async def get_channels_by_client_id(
    session: AsyncSession,
    client_id: int,
) -> list[m.Channel]:
    result = await session.scalars(
        select(m.Channel)
        .where(m.Channel.client_id == client_id)
        .order_by(m.Channel.id)
    )
    return list(result.all())


async def get_channel_settings(
    session: AsyncSession,
    channel_id: int,
) -> m.ChannelSetting | None:
    return await session.scalar(
        select(m.ChannelSetting).where(m.ChannelSetting.channel_id == channel_id)
    )


async def set_active_channel(
    session: AsyncSession,
    client_id: int,
    channel_id: int | None,
) -> bool:
    if channel_id is not None:
        owned_channel_id = await session.scalar(
            select(m.Channel.id).where(
                m.Channel.id == channel_id,
                m.Channel.client_id == client_id,
            )
        )
        if owned_channel_id is None:
            return False

    statement = mysql_insert(m.ClientPreference).values(
        client_id=client_id,
        active_channel_id=channel_id,
    )
    statement = statement.on_duplicate_key_update(
        active_channel_id=statement.inserted.active_channel_id
    )
    await session.execute(statement)
    return True


async def get_active_channel(
    session: AsyncSession,
    client_id: int,
) -> m.Channel | None:
    preference = await session.get(m.ClientPreference, client_id)
    if preference is not None and preference.active_channel_id is not None:
        channel = await session.scalar(
            select(m.Channel).where(
                m.Channel.id == preference.active_channel_id,
                m.Channel.client_id == client_id,
            )
        )
        if channel is not None:
            return channel

    channels = await get_channels_by_client_id(session, client_id)
    if not channels:
        await set_active_channel(session, client_id, None)
        return None

    await set_active_channel(session, client_id, channels[0].id)
    return channels[0]


async def set_channel_notifications(
    session: AsyncSession,
    channel_id: int,
    enabled: bool,
) -> None:
    await session.execute(
        update(m.ChannelSetting)
        .where(m.ChannelSetting.channel_id == channel_id)
        .values(notify_publications=int(enabled), updated_at=utcnow())
    )


async def bind_channel(
    session: AsyncSession,
    client_id: int,
    tg_channel_id: int,
    username: str | None = None,
    title: str | None = None,
) -> int:
    channel = await session.scalar(
        select(m.Channel)
        .where(m.Channel.tg_channel_id == tg_channel_id)
        .with_for_update()
    )

    if channel is not None:
        if channel.status in {"active", "paused_no_rights"}:
            if channel.client_id != client_id:
                raise ChannelAlreadyBound(
                    f"Telegram channel {tg_channel_id} belongs to another client"
                )
            return channel.id

        if channel.status in {"removed", "deleted"}:
            await session.execute(
                update(m.Channel)
                .where(m.Channel.id == channel.id)
                .values(client_id=client_id, status="active")
            )
        return channel.id

    statement = mysql_insert(m.Channel).values(
        client_id=client_id,
        tg_channel_id=tg_channel_id,
        username=username,
        title=title,
        status="active",
    )
    result = await session.execute(statement)
    if result.lastrowid is not None:
        return int(result.lastrowid)

    channel_id = await session.scalar(
        select(m.Channel.id).where(m.Channel.tg_channel_id == tg_channel_id)
    )
    if channel_id is None:
        raise RuntimeError("Channel insert completed without returning a channel id")
    return channel_id


async def save_settings(
    session: AsyncSession,
    channel_id: int,
    mode: str | None = None,
    collect_interval_sec: int | None = None,
    generate_interval_sec: int | None = None,
    quiet_enabled: int | None = None,
    quiet_from: time | None = None,
    quiet_to: time | None = None,
    drafts_limit: int | None = None,
) -> None:
    settings_values = {
        "mode": mode,
        "collect_interval_sec": collect_interval_sec,
        "generate_interval_sec": generate_interval_sec,
        "quiet_enabled": quiet_enabled,
        "quiet_from": quiet_from,
        "quiet_to": quiet_to,
        "drafts_limit": drafts_limit,
    }
    provided_values = {
        key: value for key, value in settings_values.items() if value is not None
    }

    statement = mysql_insert(m.ChannelSetting).values(
        channel_id=channel_id,
        **provided_values,
    )
    if provided_values:
        updates = {key: statement.inserted[key] for key in provided_values}
        updates["updated_at"] = utcnow()
        statement = statement.on_duplicate_key_update(**updates)
    else:
        statement = statement.prefix_with("IGNORE")

    await session.execute(statement)


async def set_channel_topics(
    session: AsyncSession,
    channel_id: int,
    topic_codes: list[str],
) -> None:
    unique_topic_codes = list(dict.fromkeys(topic_codes))
    topic_ids_by_code: dict[str, int] = {}

    if unique_topic_codes:
        result = await session.execute(
            select(m.Topic.code, m.Topic.id).where(
                m.Topic.code.in_(unique_topic_codes)
            )
        )
        topic_ids_by_code = {
            topic_code: topic_id for topic_code, topic_id in result.all()
        }
        missing_codes = set(unique_topic_codes) - topic_ids_by_code.keys()
        if missing_codes:
            raise ValueError(f"Unknown topic codes: {sorted(missing_codes)}")

    await session.execute(
        delete(m.ChannelTopic).where(m.ChannelTopic.channel_id == channel_id)
    )
    session.add_all(
        m.ChannelTopic(channel_id=channel_id, topic_id=topic_ids_by_code[topic_code])
        for topic_code in unique_topic_codes
    )


async def get_channel_topic_codes(
    session: AsyncSession,
    channel_id: int,
) -> list[str]:
    result = await session.scalars(
        select(m.Topic.code)
        .join(m.ChannelTopic, m.ChannelTopic.topic_id == m.Topic.id)
        .where(m.ChannelTopic.channel_id == channel_id)
        .order_by(m.Topic.sort_order, m.Topic.code)
    )
    return list(result.all())


async def get_topic_by_code(
    session: AsyncSession,
    topic_code: str,
) -> m.Topic | None:
    return await session.scalar(
        select(m.Topic).where(m.Topic.code == topic_code)
    )


async def get_active_topics(session: AsyncSession) -> list[m.Topic]:
    result = await session.scalars(
        select(m.Topic)
        .where(m.Topic.is_active == 1)
        .order_by(m.Topic.sort_order)
    )
    return list(result.all())


async def upsert_news_item(session: AsyncSession, item: NewsItem) -> bool:
    source_code = item.source_code.value
    source_id = await session.scalar(
        select(m.Source.id).where(m.Source.code == source_code)
    )
    if source_id is None:
        raise ValueError(f"Unknown source code: {source_code}")

    topic_id = await session.scalar(
        select(m.Topic.id).where(m.Topic.code == item.topic_code)
    )
    if topic_id is None:
        raise ValueError(f"Unknown topic code: {item.topic_code}")

    fetched_at = item.fetched_at or utcnow()
    statement = mysql_insert(m.NewsItem).values(
        source_id=source_id,
        topic_id=topic_id,
        external_id=item.external_id,
        dedup_hash=item.dedup_hash(),
        url=item.url,
        title=item.title,
        body=item.body,
        image_url=item.image_url,
        tg_file_id=None,
        published_at=item.published_at,
        fetched_at=fetched_at,
        expires_at=fetched_at + timedelta(hours=72),
        status="new",
        cluster_id=None,
    )
    result = await session.execute(statement.prefix_with("IGNORE"))
    return result.rowcount == 1


async def get_new_items(
    session: AsyncSession,
    topic_code: str,
) -> list[m.NewsItem]:
    result = await session.scalars(
        select(m.NewsItem)
        .join(m.Topic, m.Topic.id == m.NewsItem.topic_id)
        .where(m.Topic.code == topic_code, m.NewsItem.status == "new")
        .order_by(m.NewsItem.published_at.desc(), m.NewsItem.fetched_at.desc())
    )
    return list(result.all())


async def count_news_by_topic(session: AsyncSession) -> dict[str, int]:
    result = await session.execute(
        select(m.Topic.code, func.count(m.NewsItem.id))
        .select_from(m.Topic)
        .outerjoin(m.NewsItem, m.NewsItem.topic_id == m.Topic.id)
        .group_by(m.Topic.id, m.Topic.code)
    )
    return {topic_code: count for topic_code, count in result.all()}


async def insert_cluster(
    session: AsyncSession,
    topic_code: str,
    fingerprint: str,
    summary: str,
    facts: dict[str, Any] | list[Any] | None = None,
) -> int | None:
    topic_id = await session.scalar(
        select(m.Topic.id).where(m.Topic.code == topic_code)
    )
    if topic_id is None:
        raise ValueError(f"Unknown topic code: {topic_code}")

    created_at = utcnow()
    statement = mysql_insert(m.EventCluster).values(
        topic_id=topic_id,
        fingerprint=fingerprint,
        summary=summary,
        facts=facts,
        status="fresh",
        created_at=created_at,
        expires_at=created_at + timedelta(hours=48),
    )
    result = await session.execute(statement.prefix_with("IGNORE"))
    if result.rowcount != 1:
        return None
    if result.lastrowid is None:
        raise RuntimeError("Cluster insert completed without returning a cluster id")
    return int(result.lastrowid)


async def mark_items_clustered(
    session: AsyncSession,
    item_ids: list[int],
    cluster_id: int,
) -> None:
    if not item_ids:
        return

    await session.execute(
        update(m.NewsItem)
        .where(m.NewsItem.id.in_(item_ids))
        .values(status="clustered", cluster_id=cluster_id)
    )


async def get_ripe_topics(session: AsyncSession) -> list[str]:
    now = utcnow()
    elapsed_seconds = func.timestampdiff(
        literal_column("SECOND"),
        m.Topic.last_collected_at,
        now,
    )
    statement = (
        select(m.Topic.code)
        .select_from(m.Topic)
        .join(m.ChannelTopic, m.ChannelTopic.topic_id == m.Topic.id)
        .join(m.Channel, m.Channel.id == m.ChannelTopic.channel_id)
        .join(m.ChannelSetting, m.ChannelSetting.channel_id == m.Channel.id)
        .where(m.Channel.status == "active")
        .group_by(m.Topic.id, m.Topic.code, m.Topic.last_collected_at)
        .having(
            or_(
                m.Topic.last_collected_at.is_(None),
                elapsed_seconds >= func.min(m.ChannelSetting.collect_interval_sec),
            )
        )
    )
    result = await session.scalars(statement)
    return list(result.all())


async def update_topic_last_collected(
    session: AsyncSession,
    topic_code: str,
) -> None:
    await session.execute(
        update(m.Topic)
        .where(m.Topic.code == topic_code)
        .values(last_collected_at=utcnow())
    )


async def delete_expired_news(session: AsyncSession) -> int:
    result = await session.execute(
        delete(m.NewsItem).where(m.NewsItem.expires_at < utcnow())
    )
    return result.rowcount or 0


async def delete_expired_clusters(session: AsyncSession) -> int:
    result = await session.execute(
        delete(m.EventCluster).where(m.EventCluster.expires_at < utcnow())
    )
    return result.rowcount or 0


async def pick_fresh_cluster(
    session: AsyncSession,
    channel_id: int,
) -> m.EventCluster | None:
    existing_draft = (
        select(m.Draft.id)
        .where(
            m.Draft.channel_id == channel_id,
            m.Draft.cluster_id == m.EventCluster.id,
        )
        .exists()
    )
    return await session.scalar(
        select(m.EventCluster)
        .join(m.ChannelTopic, m.ChannelTopic.topic_id == m.EventCluster.topic_id)
        .where(
            m.ChannelTopic.channel_id == channel_id,
            m.EventCluster.status == "fresh",
            ~existing_draft,
        )
        .order_by(m.EventCluster.created_at.desc())
        .limit(1)
    )


async def count_pending_drafts(session: AsyncSession, channel_id: int) -> int:
    count = await session.scalar(
        select(func.count(m.Draft.id)).where(
            m.Draft.channel_id == channel_id,
            m.Draft.status == "pending",
        )
    )
    return count or 0


async def create_draft(
    session: AsyncSession,
    channel_id: int,
    cluster_id: int | None,
    text: str,
    image_url: str | None = None,
    image_file_id: str | None = None,
) -> int:
    drafts_limit = await session.scalar(
        select(m.ChannelSetting.drafts_limit).where(
            m.ChannelSetting.channel_id == channel_id
        )
    )
    if drafts_limit is None:
        drafts_limit = 10

    if await count_pending_drafts(session, channel_id) >= drafts_limit:
        raise DraftLimitExceeded(f"Pending draft limit reached for channel {channel_id}")

    draft = m.Draft(
        channel_id=channel_id,
        cluster_id=cluster_id,
        version=1,
        text=text,
        image_url=image_url,
        image_file_id=image_file_id,
        status="pending",
    )
    session.add(draft)
    await session.flush()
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
    statement = (
        select(m.Draft, m.Channel, m.Client)
        .join(m.Channel, m.Channel.id == m.Draft.channel_id)
        .join(m.Client, m.Client.id == m.Channel.client_id)
        .where(m.Draft.id == draft_id)
    )
    row = (await session.execute(statement)).first()
    if row is None:
        return None

    draft, channel, client = row
    return {
        "draft": draft,
        "channel": channel,
        "owner_tg_user_id": client.tg_user_id,
        "owner_chat_id": client.tg_chat_id,
    }


async def set_draft_preview_id(
    session: AsyncSession,
    draft_id: int,
    message_id: int,
) -> None:
    await session.execute(
        update(m.Draft)
        .where(m.Draft.id == draft_id)
        .values(preview_message_id=message_id)
    )


async def update_draft(
    session: AsyncSession,
    draft_id: int,
    text: str | None = None,
    image_url: str | None = None,
    image_file_id: str | None = None,
) -> None:
    values: dict[str, Any] = {"version": m.Draft.version + 1, "updated_at": utcnow()}
    if text is not None:
        values["text"] = text
    if image_url is not None:
        values["image_url"] = image_url
    if image_file_id is not None:
        values["image_file_id"] = image_file_id

    await session.execute(
        update(m.Draft).where(m.Draft.id == draft_id).values(**values)
    )


async def set_draft_status(
    session: AsyncSession,
    draft_id: int,
    status: str,
) -> None:
    values: dict[str, Any] = {"status": status}
    if status in {"approved", "rejected", "published"}:
        values["decided_at"] = utcnow()

    await session.execute(
        update(m.Draft).where(m.Draft.id == draft_id).values(**values)
    )


async def expire_pending_drafts(session: AsyncSession) -> int:
    cutoff = utcnow() - timedelta(hours=24)
    result = await session.execute(
        update(m.Draft)
        .where(m.Draft.status == "pending", m.Draft.created_at < cutoff)
        .values(status="expired", updated_at=utcnow())
    )
    return result.rowcount or 0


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


async def upsert_job(
    session: AsyncSession,
    channel_id: int,
    arq_job_id: str | None = None,
    status: str = "scheduled",
) -> int:
    statement = mysql_insert(m.Job).values(
        channel_id=channel_id,
        arq_job_id=arq_job_id,
        status=status,
    )
    statement = statement.on_duplicate_key_update(
        arq_job_id=statement.inserted.arq_job_id,
        status=statement.inserted.status,
        updated_at=utcnow(),
    )
    await session.execute(statement)

    job_id = await session.scalar(select(m.Job.id).where(m.Job.channel_id == channel_id))
    if job_id is None:
        raise RuntimeError("Job upsert completed without returning a job id")
    return job_id


async def get_channels_due_for_generation(
    session: AsyncSession,
) -> list[dict]:
    now = utcnow()
    result = await session.execute(
        select(
            m.Channel.id.label("channel_id"),
            m.ChannelSetting.generate_interval_sec,
            m.ChannelSetting.drafts_limit,
            m.ChannelSetting.mode,
        )
        .select_from(m.Channel)
        .join(m.Job, m.Job.channel_id == m.Channel.id)
        .join(m.ChannelSetting, m.ChannelSetting.channel_id == m.Channel.id)
        .where(
            m.Channel.status == "active",
            m.Job.status == "scheduled",
            or_(m.Job.next_run_at.is_(None), m.Job.next_run_at <= now),
        )
    )
    return [dict(row._mapping) for row in result.all()]


async def set_job_status(
    session: AsyncSession,
    channel_id: int,
    status: str,
    last_error: str | None = None,
    next_run_at: datetime | None = None,
    last_run_at: datetime | None = None,
    consecutive_failures: int | None = None,
    error_notified_at: datetime | None = None,
) -> None:
    values: dict[str, Any] = {"status": status, "updated_at": utcnow()}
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

    await session.execute(
        update(m.Job).where(m.Job.channel_id == channel_id).values(**values)
    )


__all__ = [
    "ChannelAlreadyBound",
    "DraftLimitExceeded",
    "NewsItem",
    "NewsSource",
    "upsert_client",
    "get_channel_by_tg_id",
    "get_channel_by_client_id",
    "get_channels_by_client_id",
    "get_channel_settings",
    "set_active_channel",
    "get_active_channel",
    "set_channel_notifications",
    "bind_channel",
    "save_settings",
    "set_channel_topics",
    "get_channel_topic_codes",
    "get_topic_by_code",
    "get_active_topics",
    "upsert_news_item",
    "get_new_items",
    "count_news_by_topic",
    "insert_cluster",
    "mark_items_clustered",
    "get_ripe_topics",
    "update_topic_last_collected",
    "delete_expired_news",
    "delete_expired_clusters",
    "pick_fresh_cluster",
    "count_pending_drafts",
    "create_draft",
    "get_draft",
    "get_draft_context",
    "set_draft_preview_id",
    "update_draft",
    "set_draft_status",
    "expire_pending_drafts",
    "get_publication_by_draft",
    "mark_publication_failed",
    "create_publication_sending",
    "mark_publication_sent",
    "upsert_job",
    "get_channels_due_for_generation",
    "set_job_status",
]

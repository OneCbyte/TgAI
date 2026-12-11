from datetime import datetime, timedelta

from sqlalchemy import delete, exists, false, func, literal_column, or_, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from contracts.news import NewsItem
from db import models as m
from db.repos_core import (
    CONSUMPTION_JOURNAL_TTL_DAYS,
    EVENT_HISTORY_TTL_DAYS,
    GROUPED_NEWS_CANDIDATE_HOURS,
    GROUPED_NEWS_TTL_HOURS,
    GROUPING_EXISTING_LIMIT,
    GROUPING_MAX_WAIT_SEC,
    GROUPING_TRIGGER_N,
    IMAGE_CACHE_TTL_DAYS,
    NEWS_SEEN_TTL_HOURS,
    NEWS_TTL_HOURS,
    NOTIFICATION_LOG_TTL_DAYS,
    TTL_CLEANUP_BATCH,
    _owner_member_rank_subquery,
    resolve_timezone_name,
)
from db.session import utcnow


def _update_news_item_values(item: NewsItem) -> dict:
    values = {
        "url": func.coalesce(item.url, m.NewsItem.url),
        "body": func.coalesce(item.body, m.NewsItem.body),
        "snippet": func.coalesce(item.snippet, m.NewsItem.snippet),
        "image_url": func.coalesce(item.image_url, m.NewsItem.image_url),
        "published_at": func.coalesce(
            item.published_at,
            m.NewsItem.published_at,
        ),
    }
    image_urls = item.image_urls or ([item.image_url] if item.image_url else None)
    if image_urls:
        values["image_urls"] = image_urls
    return values


async def _touch_news_seen(
    session: AsyncSession,
    *,
    source_id: int,
    item: NewsItem,
    fetched_at: datetime,
    topic_id: int | None = None,
) -> bool:
    """Return True if this is the first sighting of the item globally."""

    statement = (
        mysql_insert(m.NewsSeen)
        .values(
            source_id=source_id,
            topic_id=topic_id,
            external_id=item.external_id,
            dedup_hash=item.dedup_hash(),
            first_seen_at=fetched_at,
            last_seen_at=fetched_at,
            expires_at=fetched_at + timedelta(hours=NEWS_SEEN_TTL_HOURS),
        )
        .prefix_with("IGNORE")
    )
    result = await session.execute(statement)
    if result.rowcount == 1:
        return True

    await session.execute(
        update(m.NewsSeen)
        .where(
            m.NewsSeen.source_id == source_id,
            m.NewsSeen.external_id == item.external_id,
        )
        .values(
            last_seen_at=fetched_at,
            expires_at=fetched_at + timedelta(hours=NEWS_SEEN_TTL_HOURS),
        )
    )
    return False


async def upsert_news_item(session: AsyncSession, item: NewsItem) -> bool:
    source_code = item.source_code
    source_id = await session.scalar(
        select(m.Source.id).where(m.Source.code == source_code)
    )
    if source_id is None:
        raise ValueError(f"Unknown source code: {source_code}")

    topic_id: int | None = None
    if item.topic_code is not None:
        topic_id = await session.scalar(
            select(m.Topic.id).where(m.Topic.code == item.topic_code)
        )
        if topic_id is None:
            raise ValueError(f"Unknown topic code: {item.topic_code}")

    fetched_at = item.fetched_at or utcnow()
    existing = (
        await session.execute(
            select(m.NewsItem.id, m.NewsItem.topic_id).where(
                m.NewsItem.source_id == source_id,
                m.NewsItem.external_id == item.external_id,
            )
        )
    ).one_or_none()
    if existing is not None:
        values = _update_news_item_values(item)
        if existing.topic_id is None and topic_id is not None:
            values["topic_id"] = topic_id
        await session.execute(
            update(m.NewsItem)
            .where(m.NewsItem.id == existing.id)
            .values(**values)
        )
        await _touch_news_seen(
            session,
            source_id=source_id,
            topic_id=topic_id,
            item=item,
            fetched_at=fetched_at,
        )
        return False

    first_sighting = await _touch_news_seen(
        session,
        source_id=source_id,
        topic_id=topic_id,
        item=item,
        fetched_at=fetched_at,
    )
    if not first_sighting:
        return False

    statement = mysql_insert(m.NewsItem).values(
        source_id=source_id,
        topic_id=topic_id,
        external_id=item.external_id,
        dedup_hash=item.dedup_hash(),
        url=item.url,
        title=item.title,
        snippet=item.snippet,
        body=item.body,
        image_url=item.image_url,
        image_urls=item.image_urls or ([item.image_url] if item.image_url else None),
        published_at=item.published_at,
        fetched_at=fetched_at,
        expires_at=fetched_at + timedelta(hours=NEWS_TTL_HOURS),
        status="new",
        grouped_news_id=None,
    )
    result = await session.execute(statement.prefix_with("IGNORE"))
    if result.rowcount == 1:
        return True

    # A concurrent collector inserted the row between our SELECT and INSERT.
    await session.execute(
        update(m.NewsItem)
        .where(
            m.NewsItem.source_id == source_id,
            m.NewsItem.external_id == item.external_id,
        )
        .values(**_update_news_item_values(item))
    )
    return False


async def get_new_items(
    session: AsyncSession,
    limit: int | None = None,
) -> list[m.NewsItem]:
    statement = (
        select(m.NewsItem)
        .where(m.NewsItem.status == "new")
        .order_by(m.NewsItem.fetched_at.asc(), m.NewsItem.id.asc())
    )
    if limit is not None:
        statement = statement.limit(limit)
    result = await session.scalars(statement)
    return list(result.all())


async def get_recent_grouped_news(
    session: AsyncSession,
    hours: int = GROUPED_NEWS_CANDIDATE_HOURS,
    limit: int = GROUPING_EXISTING_LIMIT,
) -> list[m.GroupedNews]:
    now = utcnow()
    cutoff = now - timedelta(hours=hours)
    result = await session.scalars(
        select(m.GroupedNews)
        .where(
            m.GroupedNews.status == "fresh",
            m.GroupedNews.created_at >= cutoff,
            m.GroupedNews.expires_at > now,
        )
        .order_by(m.GroupedNews.created_at.desc())
        .limit(limit)
    )
    return list(result.all())


async def get_grouped_news_by_fingerprint(
    session: AsyncSession,
    fingerprint: str,
) -> m.GroupedNews | None:
    return await session.scalar(
        select(m.GroupedNews).where(m.GroupedNews.fingerprint == fingerprint)
    )


async def get_grouped_news_sources(
    session: AsyncSession,
    grouped_news_id: int,
) -> list[m.GroupedNewsSource]:
    result = await session.scalars(
        select(m.GroupedNewsSource)
        .where(m.GroupedNewsSource.grouped_news_id == grouped_news_id)
        .order_by(m.GroupedNewsSource.position, m.GroupedNewsSource.id)
    )
    sources = list(result.all())
    missing = [
        source
        for source in sources
        if not source.body and source.news_item_id is not None
    ]
    if missing:
        item_ids = [source.news_item_id for source in missing]
        rows = await session.execute(
            select(
                m.NewsItem.id,
                m.NewsItem.body,
                m.NewsItem.snippet,
            ).where(m.NewsItem.id.in_(item_ids))
        )
        by_id = {
            row.id: row.body or row.snippet
            for row in rows
        }
        for source in missing:
            source.body = by_id.get(source.news_item_id)
    return sources


async def count_grouped_news_sources(
    session: AsyncSession,
    grouped_news_id: int,
) -> int:
    count = await session.scalar(
        select(func.count(m.GroupedNewsSource.id)).where(
            m.GroupedNewsSource.grouped_news_id == grouped_news_id
        )
    )
    return int(count or 0)


async def list_source_names(session: AsyncSession) -> dict[int, str]:
    result = await session.execute(
        select(m.Source.id, m.Source.display_name, m.Source.code)
    )
    return {
        source_id: display_name or code
        for source_id, display_name, code in result.all()
    }


async def get_grouped_news_image_urls(
    session: AsyncSession,
    grouped_news_id: int,
    source_ids: set[int] | None = None,
) -> list[str]:
    statement = (
        select(
            m.GroupedNewsSource.image_urls,
            m.GroupedNewsSource.news_item_id,
        )
        .where(m.GroupedNewsSource.grouped_news_id == grouped_news_id)
        .order_by(
            m.GroupedNewsSource.position,
            m.GroupedNewsSource.id,
        )
    )
    if source_ids is not None:
        statement = statement.where(
            m.GroupedNewsSource.source_id.in_(source_ids)
        )
    sources = list((await session.execute(statement)).all())
    fallback_ids = [
        news_item_id
        for image_urls, news_item_id in sources
        if not image_urls and news_item_id is not None
    ]
    fallback: dict[int, list[str]] = {}
    if fallback_ids:
        rows = await session.execute(
            select(m.NewsItem.id, m.NewsItem.image_urls, m.NewsItem.image_url)
            .where(m.NewsItem.id.in_(fallback_ids))
        )
        for item_id, image_urls, image_url in rows:
            candidates = image_urls or ([image_url] if image_url else [])
            fallback[item_id] = [
                url for url in candidates if isinstance(url, str) and url
            ]

    result: list[str] = []
    for image_urls, news_item_id in sources:
        candidates = image_urls or fallback.get(news_item_id, [])
        if isinstance(candidates, str):
            candidates = [candidates]
        for image_url in candidates:
            if isinstance(image_url, str) and image_url and image_url not in result:
                result.append(image_url)
    return result


async def count_news_by_topic(session: AsyncSession) -> dict[str, int]:
    result = await session.execute(
        select(m.Topic.code, func.count(m.NewsItem.id))
        .select_from(m.Topic)
        .outerjoin(m.NewsItem, m.NewsItem.topic_id == m.Topic.id)
        .group_by(m.Topic.id, m.Topic.code)
    )
    return {topic_code: count for topic_code, count in result.all()}


async def insert_grouped_news(
    session: AsyncSession,
    topic_code: str,
    fingerprint: str,
    title: str,
) -> int | None:
    topic_id = await session.scalar(
        select(m.Topic.id).where(m.Topic.code == topic_code)
    )
    if topic_id is None:
        raise ValueError(f"Unknown topic code: {topic_code}")

    created_at = utcnow()
    statement = mysql_insert(m.GroupedNews).values(
        topic_id=topic_id,
        fingerprint=fingerprint,
        title=title,
        status="fresh",
        created_at=created_at,
        expires_at=created_at + timedelta(hours=GROUPED_NEWS_TTL_HOURS),
    )
    result = await session.execute(statement.prefix_with("IGNORE"))
    if result.rowcount != 1:
        return None
    if result.lastrowid is None:
        raise RuntimeError("Grouped news insert completed without returning an id")
    return int(result.lastrowid)




async def extend_grouped_news_expiry(
    session: AsyncSession,
    grouped_news_id: int,
) -> None:
    await session.execute(
        update(m.GroupedNews)
        .where(m.GroupedNews.id == grouped_news_id)
        .values(
            status="fresh",
            expires_at=utcnow()
            + timedelta(hours=GROUPED_NEWS_TTL_HOURS),
        )
    )


async def insert_grouped_news_source_data(
    session: AsyncSession,
    *,
    grouped_news_id: int,
    news_item_id: int | None,
    source_id: int | None,
    source_name: str,
    title: str,
    body: str | None,
    url: str | None,
    published_at,
    position: int,
    snippet: str | None = None,
    image_urls: list[str] | None = None,
) -> None:
    statement = mysql_insert(m.GroupedNewsSource).values(
        grouped_news_id=grouped_news_id,
        news_item_id=news_item_id,
        source_id=source_id,
        source_name=source_name,
        title=title,
        body=body,
        snippet=snippet,
        image_urls=image_urls,
        url=url,
        published_at=published_at,
        position=position,
        created_at=utcnow(),
    )
    await session.execute(statement.prefix_with("IGNORE"))


async def insert_grouped_news_source(
    session: AsyncSession,
    grouped_news_id: int,
    item: m.NewsItem,
    position: int = 0,
    source_name: str | None = None,
) -> None:
    if not source_name:
        source_name = await session.scalar(
            select(m.Source.display_name).where(m.Source.id == item.source_id)
        )
    if not source_name:
        source_name = await session.scalar(
            select(m.Source.code).where(m.Source.id == item.source_id)
        )
    await insert_grouped_news_source_data(
        session,
        grouped_news_id=grouped_news_id,
        news_item_id=item.id,
        source_id=item.source_id,
        source_name=source_name or str(item.source_id),
        title=item.title,
        body=item.body or item.snippet,
        snippet=item.snippet,
        url=item.url,
        published_at=item.published_at,
        position=position,
        image_urls=item.image_urls or ([item.image_url] if item.image_url else None),
    )


async def get_ripe_sources(session: AsyncSession) -> list[m.Source]:
    now = utcnow()
    elapsed_seconds = func.timestampdiff(
        literal_column("SECOND"),
        m.Source.last_parsed_at,
        now,
    )
    statement = (
        select(m.Source)
        .outerjoin(
            m.TelegramSource,
            m.TelegramSource.source_id == m.Source.id,
        )
        .where(
            m.Source.is_enabled == 1,
            m.Source.kind.in_(("site", "telegram")),
            or_(
                m.Source.kind != "telegram",
                m.TelegramSource.status.is_(None),
                m.TelegramSource.status != "paused",
            ),
            or_(
                m.Source.last_parsed_at.is_(None),
                elapsed_seconds >= m.Source.poll_interval_sec,
            ),
        )
        .order_by(m.Source.last_parsed_at.asc(), m.Source.id.asc())
    )
    result = await session.scalars(statement)
    return list(result.all())


async def update_source_last_parsed(
    session: AsyncSession,
    source_id: int,
) -> None:
    await session.execute(
        update(m.Source)
        .where(m.Source.id == source_id)
        .values(last_parsed_at=utcnow())
    )


async def list_source_rubrics(
    session: AsyncSession,
    source_id: int,
) -> list[dict]:
    result = await session.execute(
        select(
            m.SourceTopicRubric.rubric_code,
            m.Topic.code,
        )
        .join(m.Topic, m.Topic.id == m.SourceTopicRubric.topic_id)
        .where(
            m.SourceTopicRubric.source_id == source_id,
            m.SourceTopicRubric.is_active == 1,
        )
        .order_by(m.Topic.code, m.SourceTopicRubric.rubric_code)
    )
    return [
        {"rubric_code": rubric_code, "topic_code": topic_code}
        for rubric_code, topic_code in result.all()
    ]


async def get_telegram_source(
    session: AsyncSession,
    source_id: int,
) -> m.TelegramSource | None:
    return await session.scalar(
        select(m.TelegramSource).where(
            m.TelegramSource.source_id == source_id
        )
    )


async def update_telegram_source_cursor(
    session: AsyncSession,
    source_id: int,
    last_message_id: int | None,
) -> None:
    if last_message_id is None:
        return
    await session.execute(
        update(m.TelegramSource)
        .where(m.TelegramSource.source_id == source_id)
        .values(last_message_id=last_message_id)
    )


async def mark_telegram_source_error(
    session: AsyncSession,
    source_id: int,
) -> tuple[int, str] | None:
    row = await session.scalar(
        select(m.TelegramSource)
        .where(m.TelegramSource.source_id == source_id)
        .with_for_update()
    )
    if row is None:
        return None
    row.error_count += 1
    row.status = "paused" if row.error_count >= 5 else "error"
    await session.flush()
    return row.error_count, row.status


async def mark_telegram_source_success(
    session: AsyncSession,
    source_id: int,
) -> bool:
    row = await session.scalar(
        select(m.TelegramSource)
        .where(m.TelegramSource.source_id == source_id)
        .with_for_update()
    )
    if row is None:
        return False
    row.error_count = 0
    if row.status != "removed":
        row.status = "active"
    row.last_parsed_at = utcnow()
    await session.flush()
    return True


async def get_visible_source_ids(
    session: AsyncSession,
    channel_id: int,
) -> set[int]:
    site_ids = select(m.Source.id).where(
        m.Source.kind == "site",
        m.Source.is_enabled == 1,
    )
    telegram_ids = select(m.ChannelSource.source_id).where(
        m.ChannelSource.channel_id == channel_id,
        m.ChannelSource.is_enabled == 1,
    )
    result = await session.execute(site_ids.union(telegram_ids))
    return {int(source_id) for source_id in result.scalars().all()}


async def get_source_last_post_times(
    session: AsyncSession,
    source_ids: list[int],
) -> dict[int, datetime]:
    if not source_ids:
        return {}
    result = await session.execute(
        select(
            m.GroupedNewsSource.source_id,
            func.max(m.GroupedNewsSource.published_at),
        )
        .where(
            m.GroupedNewsSource.source_id.in_(source_ids),
            m.GroupedNewsSource.published_at.is_not(None),
        )
        .group_by(m.GroupedNewsSource.source_id)
    )
    return {
        int(source_id): published_at
        for source_id, published_at in result.all()
        if published_at is not None
    }


async def get_source_kinds(session: AsyncSession) -> dict[int, str]:
    result = await session.execute(
        select(m.Source.id, m.Source.kind)
    )
    return {source_id: kind for source_id, kind in result.all()}


async def get_topic_codes(session: AsyncSession) -> dict[int, str]:
    result = await session.execute(
        select(m.Topic.id, m.Topic.code).order_by(m.Topic.sort_order)
    )
    return {topic_id: code for topic_id, code in result.all()}


async def get_new_pool_stats(
    session: AsyncSession,
) -> tuple[int, datetime | None]:
    count, oldest = (
        await session.execute(
            select(
                func.count(m.NewsItem.id),
                func.min(m.NewsItem.fetched_at),
            ).where(m.NewsItem.status == "new")
        )
    ).one()
    return int(count or 0), oldest


async def grouping_is_due(
    session: AsyncSession,
    *,
    now: datetime | None = None,
) -> bool:
    count, oldest = await get_new_pool_stats(session)
    if count >= GROUPING_TRIGGER_N:
        return True
    if oldest is None:
        return False
    return (now or utcnow()) - oldest >= timedelta(
        seconds=GROUPING_MAX_WAIT_SEC
    )


async def update_topic_last_collected(
    session: AsyncSession,
    topic_code: str,
) -> None:
    await session.execute(
        update(m.Topic)
        .where(m.Topic.code == topic_code)
        .values(last_collected_at=utcnow())
    )


async def update_topic_last_grouped(
    session: AsyncSession,
    topic_code: str,
) -> None:
    await session.execute(
        update(m.Topic)
        .where(m.Topic.code == topic_code)
        .values(last_grouped_at=utcnow())
    )


async def get_topic_last_grouped(
    session: AsyncSession,
    topic_code: str,
) -> datetime | None:
    return await session.scalar(
        select(m.Topic.last_grouped_at).where(m.Topic.code == topic_code)
    )


async def has_active_topic_channels(
    session: AsyncSession,
    topic_code: str,
) -> bool:
    count = await session.scalar(
        select(func.count(func.distinct(m.Channel.id)))
        .select_from(m.Topic)
        .join(m.ChannelTopic, m.ChannelTopic.topic_id == m.Topic.id)
        .join(m.Channel, m.Channel.id == m.ChannelTopic.channel_id)
        .join(m.ChannelSetting, m.ChannelSetting.channel_id == m.Channel.id)
        .where(
            m.Topic.code == topic_code,
            m.Channel.status == "active",
            m.ChannelSetting.sleep_enabled == 0,
        )
    )
    return bool(count)


async def delete_expired_news(session: AsyncSession) -> int:
    result = await session.execute(
        delete(m.NewsItem).where(m.NewsItem.expires_at < utcnow())
    )
    return result.rowcount or 0


async def delete_expired_grouped_news(session: AsyncSession) -> int:
    result = await session.execute(
        delete(m.GroupedNews).where(m.GroupedNews.expires_at < utcnow())
    )
    return result.rowcount or 0


async def delete_news_items(
    session: AsyncSession,
    item_ids: list[int],
) -> int:
    if not item_ids:
        return 0
    result = await session.execute(
        delete(m.NewsItem).where(m.NewsItem.id.in_(item_ids))
    )
    return result.rowcount or 0


async def delete_news_items_for_groups(
    session: AsyncSession,
    group_ids: list[int],
) -> int:
    if not group_ids:
        return 0
    result = await session.execute(
        delete(m.NewsItem).where(m.NewsItem.grouped_news_id.in_(group_ids))
    )
    return result.rowcount or 0


async def insert_event_history(
    session: AsyncSession,
    *,
    grouped_news_id: int,
    anchor_key: str,
    title: str,
    snippet: str | None = None,
    url: str | None = None,
    created_at: datetime | None = None,
) -> bool:
    created = created_at or utcnow()
    statement = (
        mysql_insert(m.EventHistory)
        .values(
            grouped_news_id=grouped_news_id,
            anchor_key=anchor_key,
            title=title,
            snippet=snippet,
            url=url,
            origin="grouping",
            created_at=created,
            expires_at=created
            + timedelta(days=EVENT_HISTORY_TTL_DAYS),
        )
        .prefix_with("IGNORE")
    )
    result = await session.execute(statement)
    return (result.rowcount or 0) > 0


async def list_recent_event_history(
    session: AsyncSession,
    *,
    days: int = EVENT_HISTORY_TTL_DAYS,
    limit: int = 300,
) -> list[m.EventHistory]:
    """Recent grouping snapshots used by the read-only topic preview."""

    cutoff = utcnow() - timedelta(days=days)
    result = await session.scalars(
        select(m.EventHistory)
        .where(
            m.EventHistory.origin == "grouping",
            m.EventHistory.created_at >= cutoff,
        )
        .order_by(
            m.EventHistory.created_at.desc(),
            m.EventHistory.id.desc(),
        )
        .limit(max(0, limit))
    )
    return list(result.all())


async def delete_expired_event_history(session: AsyncSession) -> int:
    result = await session.execute(
        delete(m.EventHistory).where(m.EventHistory.expires_at < utcnow())
    )
    return result.rowcount or 0


async def delete_expired_news_seen(session: AsyncSession) -> int:
    result = await session.execute(
        delete(m.NewsSeen).where(m.NewsSeen.expires_at < utcnow())
    )
    return result.rowcount or 0


async def delete_expired_notification_log(session: AsyncSession) -> int:
    cutoff = utcnow() - timedelta(days=NOTIFICATION_LOG_TTL_DAYS)
    result = await session.execute(
        delete(m.NotificationLog).where(m.NotificationLog.created_at < cutoff)
    )
    return result.rowcount or 0


def add_notification_log(
    session: AsyncSession,
    *,
    client_id: int,
    kind: str,
    payload: dict | list | None = None,
    channel_id: int | None = None,
    created_at: datetime | None = None,
) -> None:
    session.add(
        m.NotificationLog(
            client_id=client_id,
            channel_id=channel_id,
            kind=kind,
            payload=payload,
            created_at=created_at or utcnow(),
        )
    )


async def delete_expired_image_cache(session: AsyncSession) -> int:
    cutoff = utcnow() - timedelta(days=IMAGE_CACHE_TTL_DAYS)
    result = await session.execute(
        delete(m.ImageCache).where(m.ImageCache.updated_at < cutoff)
    )
    return result.rowcount or 0


async def get_expired_grouped_news(
    session: AsyncSession,
    limit: int = TTL_CLEANUP_BATCH,
) -> list[m.GroupedNews]:
    if limit <= 0:
        return []
    now = utcnow()
    result = await session.scalars(
        select(m.GroupedNews)
        .where(m.GroupedNews.expires_at < now)
        .order_by(m.GroupedNews.expires_at.asc(), m.GroupedNews.id.asc())
        .limit(limit)
    )
    return list(result.all())


async def get_grouped_news_sources_bulk(
    session: AsyncSession,
    group_ids: list[int],
) -> list[m.GroupedNewsSource]:
    if not group_ids:
        return []
    result = await session.scalars(
        select(m.GroupedNewsSource)
        .where(m.GroupedNewsSource.grouped_news_id.in_(group_ids))
        .order_by(
            m.GroupedNewsSource.grouped_news_id.asc(),
            m.GroupedNewsSource.position.asc(),
            m.GroupedNewsSource.id.asc(),
        )
    )
    return list(result.all())


async def get_news_item_fallbacks(
    session: AsyncSession,
    item_ids: list[int],
) -> dict[int, dict]:
    if not item_ids:
        return {}
    rows = await session.execute(
        select(
            m.NewsItem.id,
            m.NewsItem.body,
            m.NewsItem.snippet,
            m.NewsItem.image_urls,
            m.NewsItem.image_url,
        ).where(m.NewsItem.id.in_(item_ids))
    )
    return {
        item_id: {
            "body": body,
            "snippet": snippet,
            "image_urls": image_urls,
            "image_url": image_url,
        }
        for item_id, body, snippet, image_urls, image_url in rows
    }


async def get_group_draft_channel_ids(
    session: AsyncSession,
    group_ids: list[int],
) -> dict[int, set[int]]:
    if not group_ids:
        return {}
    rows = await session.execute(
        select(m.Draft.grouped_news_id, m.Draft.channel_id).where(
            m.Draft.grouped_news_id.in_(group_ids)
        )
    )
    result: dict[int, set[int]] = {}
    for grouped_news_id, channel_id in rows:
        if grouped_news_id is None:
            continue
        result.setdefault(grouped_news_id, set()).add(channel_id)
    return result


async def get_active_topic_channels(
    session: AsyncSession,
    topic_ids: list[int],
) -> dict[int, list[dict]]:
    if not topic_ids:
        return {}
    owner_rank = _owner_member_rank_subquery()
    owner_member = aliased(m.ChannelMember)
    rows = await session.execute(
        select(
            m.ChannelTopic.topic_id,
            m.Channel.id,
            m.ChannelSetting.sleep_enabled,
            m.ChannelSetting.quiet_enabled,
            m.ChannelSetting.quiet_from,
            m.ChannelSetting.quiet_to,
            m.Channel.timezone.label("channel_timezone"),
            m.Client.timezone.label("client_timezone"),
        )
        .join(m.Channel, m.Channel.id == m.ChannelTopic.channel_id)
        .outerjoin(
            m.ChannelSetting,
            m.ChannelSetting.channel_id == m.Channel.id,
        )
        .join(owner_rank, owner_rank.c.channel_id == m.Channel.id)
        .join(owner_member, owner_member.id == owner_rank.c.member_id)
        .join(m.Client, m.Client.id == owner_member.client_id)
        .where(
            m.ChannelTopic.topic_id.in_(topic_ids),
            m.Channel.status == "active",
        )
    )
    result: dict[int, list[dict]] = {}
    for row in rows:
        result.setdefault(row.topic_id, []).append(
            {
                "channel_id": row.id,
                "sleep_enabled": int(row.sleep_enabled or 0),
                "quiet_enabled": int(row.quiet_enabled or 0),
                "quiet_from": row.quiet_from,
                "quiet_to": row.quiet_to,
                "timezone": resolve_timezone_name(
                    row.channel_timezone,
                    row.client_timezone,
                ),
            }
        )
    return result


async def delete_grouped_news_by_ids(
    session: AsyncSession,
    group_ids: list[int],
) -> int:
    if not group_ids:
        return 0
    result = await session.execute(
        delete(m.GroupedNews).where(m.GroupedNews.id.in_(group_ids))
    )
    return result.rowcount or 0


def _fresh_grouped_news_for_channel(
    channel_id: int,
    visible_source_ids: set[int],
):
    if not visible_source_ids:
        return select(m.GroupedNews).where(false())

    visible_source = exists(
        select(m.GroupedNewsSource.id).where(
            m.GroupedNewsSource.grouped_news_id == m.GroupedNews.id,
            m.GroupedNewsSource.source_id.in_(visible_source_ids),
        )
    )
    already_consumed = exists(
        select(m.ConsumptionJournal.id).where(
            m.ConsumptionJournal.channel_id == channel_id,
            m.ConsumptionJournal.grouped_news_id == m.GroupedNews.id,
        )
    )
    existing_draft = exists(
        select(m.Draft.id).where(
            m.Draft.channel_id == channel_id,
            m.Draft.grouped_news_id == m.GroupedNews.id,
        )
    )
    all_topic_selected = exists(
        select(m.ChannelTopic.channel_id)
        .join(m.Topic, m.Topic.id == m.ChannelTopic.topic_id)
        .where(
            m.ChannelTopic.channel_id == channel_id,
            m.Topic.code == "all",
        )
    )
    broad_match = exists(
        select(m.GroupedNewsTopic.id)
        .join(
            m.ChannelTopic,
            m.ChannelTopic.topic_id == m.GroupedNewsTopic.topic_id,
        )
        .where(
            m.GroupedNewsTopic.grouped_news_id == m.GroupedNews.id,
            m.ChannelTopic.channel_id == channel_id,
        )
    )
    custom_match = exists(
        select(m.GroupedNewsCustomTopic.id)
        .join(
            m.CustomTopic,
            m.CustomTopic.id == m.GroupedNewsCustomTopic.custom_topic_id,
        )
        .where(
            m.GroupedNewsCustomTopic.grouped_news_id == m.GroupedNews.id,
            m.CustomTopic.channel_id == channel_id,
            m.CustomTopic.status == "active",
            m.GroupedNewsCustomTopic.topic_version
            == m.CustomTopic.version,
        )
    )
    return (
        select(m.GroupedNews)
        .where(
            m.GroupedNews.status == "fresh",
            m.GroupedNews.expires_at > utcnow(),
            visible_source,
            ~already_consumed,
            ~existing_draft,
            or_(all_topic_selected, broad_match, custom_match),
        )
    )


async def pick_fresh_grouped_news_batch(
    session: AsyncSession,
    channel_id: int,
    limit: int,
) -> list[m.GroupedNews]:
    if limit <= 0:
        return []
    visible_source_ids = await get_visible_source_ids(session, channel_id)
    if not visible_source_ids:
        return []
    result = await session.scalars(
        _fresh_grouped_news_for_channel(channel_id, visible_source_ids)
        .order_by(m.GroupedNews.created_at.asc(), m.GroupedNews.id.asc())
        .limit(limit)
    )
    return list(result.all())


async def pick_fresh_grouped_news(
    session: AsyncSession,
    channel_id: int,
) -> m.GroupedNews | None:
    groups = await pick_fresh_grouped_news_batch(session, channel_id, 1)
    return groups[0] if groups else None


async def count_fresh_grouped_news_for_channel(
    session: AsyncSession,
    channel_id: int,
) -> int:
    visible_source_ids = await get_visible_source_ids(session, channel_id)
    if not visible_source_ids:
        return 0
    statement = _fresh_grouped_news_for_channel(
        channel_id,
        visible_source_ids,
    ).with_only_columns(func.count(m.GroupedNews.id))
    count = await session.scalar(statement)
    return int(count or 0)


async def get_group_anchor_keys(
    session: AsyncSession,
    group_ids: list[int],
) -> dict[int, str]:
    anchors: dict[int, str] = {}
    if group_ids:
        rows = await session.execute(
            select(m.EventHistory.grouped_news_id, m.EventHistory.anchor_key)
            .where(m.EventHistory.grouped_news_id.in_(group_ids))
        )
        anchors = {
            grouped_news_id: anchor_key
            for grouped_news_id, anchor_key in rows.all()
        }
    return {
        grouped_news_id: anchors.get(
            grouped_news_id,
            f"group:{grouped_news_id}",
        )
        for grouped_news_id in group_ids
    }


async def clear_generation_queue(
    session: AsyncSession,
    channel_id: int,
) -> int:
    visible_source_ids = await get_visible_source_ids(session, channel_id)
    if not visible_source_ids:
        return 0
    statement = _fresh_grouped_news_for_channel(
        channel_id,
        visible_source_ids,
    ).with_only_columns(m.GroupedNews.id)
    group_ids = list((await session.scalars(statement)).all())
    if not group_ids:
        return 0

    anchors = await get_group_anchor_keys(session, group_ids)
    now = utcnow()
    rows = [
        {
            "channel_id": channel_id,
            "grouped_news_id": grouped_news_id,
            "anchor_key": anchors[grouped_news_id],
            "kind": "skipped",
            "consumed_at": now,
        }
        for grouped_news_id in group_ids
    ]
    await session.execute(
        mysql_insert(m.ConsumptionJournal)
        .values(rows)
        .prefix_with("IGNORE")
    )
    return len(group_ids)


async def get_channel_generation_diagnostics(
    session: AsyncSession,
    channel_id: int,
) -> dict:
    job = await session.scalar(
        select(m.Job).where(m.Job.channel_id == channel_id)
    )
    waiting = await count_fresh_grouped_news_for_channel(session, channel_id)
    last_collected_at, last_grouped_at = (
        await session.execute(
            select(
                func.max(m.Topic.last_collected_at),
                func.max(m.Topic.last_grouped_at),
            )
            .select_from(m.Topic)
            .join(m.ChannelTopic, m.ChannelTopic.topic_id == m.Topic.id)
            .where(m.ChannelTopic.channel_id == channel_id)
        )
    ).one()
    return {
        "job": job,
        "waiting": waiting,
        "last_collected_at": last_collected_at,
        "last_grouped_at": last_grouped_at,
    }


async def count_pending_drafts(session: AsyncSession, channel_id: int) -> int:
    count = await session.scalar(
        select(func.count(m.Draft.id)).where(
            m.Draft.channel_id == channel_id,
            m.Draft.status == "pending",
        )
    )
    return count or 0


async def mark_group_consumed(
    session: AsyncSession,
    channel_id: int,
    grouped_news_id: int,
    *,
    kind: str = "draft",
) -> None:
    anchors = await get_group_anchor_keys(session, [grouped_news_id])
    statement = (
        mysql_insert(m.ConsumptionJournal)
        .values(
            channel_id=channel_id,
            grouped_news_id=grouped_news_id,
            anchor_key=anchors[grouped_news_id],
            kind=kind,
            consumed_at=utcnow(),
        )
        .prefix_with("IGNORE")
    )
    await session.execute(statement)


async def delete_expired_consumption_journal(
    session: AsyncSession,
) -> int:
    cutoff = utcnow() - timedelta(days=CONSUMPTION_JOURNAL_TTL_DAYS)
    result = await session.execute(
        delete(m.ConsumptionJournal).where(
            m.ConsumptionJournal.consumed_at < cutoff
        )
    )
    return result.rowcount or 0

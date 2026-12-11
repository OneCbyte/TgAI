from datetime import datetime

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.ext.asyncio import AsyncSession

from db import models as m
from db.repos_core import (
    CUSTOM_TOPICS_LIMIT,
    AccessDenied,
)


class CustomTopicLimitExceeded(Exception):
    pass


class CustomTopicTemplateExists(Exception):
    pass


ALLOWED_STATUSES = frozenset({"draft", "active", "paused"})
CONTENT_FIELDS = frozenset(
    {
        "name",
        "description",
        "scope_mode",
        "include_keywords",
        "synonyms",
        "exclude_keywords",
        "strictness",
    }
)


async def _require_topic_manager(
    session: AsyncSession,
    channel_id: int,
    client_id: int,
) -> None:
    role = await session.scalar(
        select(m.ChannelMember.role).where(
            m.ChannelMember.channel_id == channel_id,
            m.ChannelMember.client_id == client_id,
        )
    )
    if role not in ("owner", "admin"):
        raise AccessDenied(
            f"Client {client_id} cannot manage topics of channel {channel_id}"
        )


async def list_channels_with_active_custom_topics(
    session: AsyncSession,
) -> list[int]:
    result = await session.scalars(
        select(m.CustomTopic.channel_id)
        .where(m.CustomTopic.status == "active")
        .distinct()
        .order_by(m.CustomTopic.channel_id)
    )
    return list(result.all())


async def get_custom_topic(
    session: AsyncSession,
    custom_topic_id: int,
) -> m.CustomTopic | None:
    return await session.get(m.CustomTopic, custom_topic_id)


async def list_broad_topics(session: AsyncSession) -> list[m.Topic]:
    """Broad rubrics available for custom topic scope filters."""

    result = await session.scalars(
        select(m.Topic)
        .where(m.Topic.code != "all")
        .order_by(m.Topic.sort_order, m.Topic.id)
    )
    return list(result.all())


async def get_custom_topics_last_match(
    session: AsyncSession,
    custom_topic_ids: list[int],
) -> dict[int, datetime]:
    if not custom_topic_ids:
        return {}
    rows = await session.execute(
        select(
            m.GroupedNewsCustomTopic.custom_topic_id,
            func.max(m.GroupedNewsCustomTopic.decided_at),
        )
        .where(
            m.GroupedNewsCustomTopic.custom_topic_id.in_(custom_topic_ids)
        )
        .group_by(m.GroupedNewsCustomTopic.custom_topic_id)
    )
    return {
        custom_topic_id: last_match_at
        for custom_topic_id, last_match_at in rows.all()
        if last_match_at is not None
    }


async def add_custom_topic_feedback(
    session: AsyncSession,
    *,
    custom_topic_id: int,
    client_id: int,
    grouped_news_id: int | None,
    label: str = "irrelevant",
    reason: str | None = None,
) -> int:
    if label not in ("relevant", "irrelevant"):
        raise ValueError(f"Unknown custom topic feedback label: {label}")
    row = m.CustomTopicFeedback(
        custom_topic_id=custom_topic_id,
        client_id=client_id,
        grouped_news_id=grouped_news_id,
        label=label,
        reason=reason,
    )
    session.add(row)
    await session.flush()
    return row.id


async def list_custom_topics(
    session: AsyncSession,
    channel_id: int,
) -> list[m.CustomTopic]:
    result = await session.scalars(
        select(m.CustomTopic)
        .where(m.CustomTopic.channel_id == channel_id)
        .order_by(m.CustomTopic.created_at.asc(), m.CustomTopic.id.asc())
    )
    return list(result.all())


async def list_active_custom_topics(
    session: AsyncSession,
    channel_id: int,
) -> list[m.CustomTopic]:
    result = await session.scalars(
        select(m.CustomTopic)
        .where(
            m.CustomTopic.channel_id == channel_id,
            m.CustomTopic.status == "active",
        )
        .order_by(m.CustomTopic.created_at.asc(), m.CustomTopic.id.asc())
    )
    return list(result.all())


async def create_custom_topic(
    session: AsyncSession,
    *,
    channel_id: int,
    created_by_client_id: int,
    name: str,
    description: str,
    scope_mode: str,
    include_keywords: list | None = None,
    synonyms: list | None = None,
    exclude_keywords: list | None = None,
    strictness: str = "norm",
    status: str = "draft",
    template_code: str | None = None,
) -> int:
    if status not in ALLOWED_STATUSES:
        raise ValueError(f"Unknown custom topic status: {status}")
    if scope_mode not in ("all", "broad"):
        raise ValueError(f"Unknown custom topic scope: {scope_mode}")
    if strictness not in ("wider", "norm", "narrower"):
        raise ValueError(f"Unknown custom topic strictness: {strictness}")

    locked_channel_id = await session.scalar(
        select(m.Channel.id)
        .where(m.Channel.id == channel_id)
        .with_for_update()
    )
    if locked_channel_id is None:
        raise ValueError(f"Unknown channel id: {channel_id}")

    await _require_topic_manager(
        session,
        channel_id,
        created_by_client_id,
    )

    if template_code is not None:
        existing_template_id = await session.scalar(
            select(m.CustomTopic.id).where(
                m.CustomTopic.channel_id == channel_id,
                m.CustomTopic.template_code == template_code,
            )
        )
        if existing_template_id is not None:
            raise CustomTopicTemplateExists(
                f"Channel {channel_id} already has template {template_code}"
            )
    else:
        count = await session.scalar(
            select(func.count(m.CustomTopic.id)).where(
                m.CustomTopic.channel_id == channel_id,
                m.CustomTopic.template_code.is_(None),
            )
        )
        if int(count or 0) >= CUSTOM_TOPICS_LIMIT:
            raise CustomTopicLimitExceeded(
                f"Channel {channel_id} already has {CUSTOM_TOPICS_LIMIT} topics"
            )

    topic = m.CustomTopic(
        channel_id=channel_id,
        created_by_client_id=created_by_client_id,
        name=name,
        description=description,
        scope_mode=scope_mode,
        include_keywords=include_keywords,
        synonyms=synonyms,
        exclude_keywords=exclude_keywords,
        strictness=strictness,
        status=status,
        template_code=template_code,
        version=1,
    )
    session.add(topic)
    await session.flush()
    return topic.id


async def update_custom_topic(
    session: AsyncSession,
    custom_topic_id: int,
    **fields,
) -> m.CustomTopic | None:
    topic = await session.get(m.CustomTopic, custom_topic_id)
    if topic is None:
        return None

    allowed = CONTENT_FIELDS | {"status"}
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(f"Unknown custom topic fields: {sorted(unknown)}")
    if "status" in fields and fields["status"] not in ALLOWED_STATUSES:
        raise ValueError(f"Unknown custom topic status: {fields['status']}")
    if "scope_mode" in fields and fields["scope_mode"] not in ("all", "broad"):
        raise ValueError(
            f"Unknown custom topic scope: {fields['scope_mode']}"
        )
    if "strictness" in fields and fields["strictness"] not in (
        "wider",
        "norm",
        "narrower",
    ):
        raise ValueError(
            f"Unknown custom topic strictness: {fields['strictness']}"
        )

    content_changed = bool(set(fields) & CONTENT_FIELDS)
    for key, value in fields.items():
        setattr(topic, key, value)
    if content_changed:
        topic.version += 1
    await session.flush()
    return topic


async def set_custom_topic_status(
    session: AsyncSession,
    custom_topic_id: int,
    status: str,
) -> bool:
    if status not in ALLOWED_STATUSES:
        raise ValueError(f"Unknown custom topic status: {status}")
    result = await session.execute(
        update(m.CustomTopic)
        .where(m.CustomTopic.id == custom_topic_id)
        .values(status=status)
    )
    return (result.rowcount or 0) > 0


async def delete_custom_topic(
    session: AsyncSession,
    custom_topic_id: int,
) -> bool:
    result = await session.execute(
        delete(m.CustomTopic).where(m.CustomTopic.id == custom_topic_id)
    )
    return (result.rowcount or 0) > 0


async def set_custom_topic_topics(
    session: AsyncSession,
    custom_topic_id: int,
    topic_ids: list[int],
    *,
    bump_version: bool = True,
) -> int:
    topic = await session.get(m.CustomTopic, custom_topic_id)
    if topic is None:
        raise ValueError(f"Unknown custom topic id: {custom_topic_id}")

    existing_ids = set(
        await session.scalars(
            select(m.CustomTopicTopic.topic_id).where(
                m.CustomTopicTopic.custom_topic_id == custom_topic_id
            )
        )
    )
    new_ids = set(dict.fromkeys(topic_ids))
    if existing_ids != new_ids and bump_version:
        topic.version += 1

    await session.execute(
        delete(m.CustomTopicTopic).where(
            m.CustomTopicTopic.custom_topic_id == custom_topic_id
        )
    )
    if not topic_ids:
        return 0

    statement = (
        mysql_insert(m.CustomTopicTopic)
        .values(
            [
                {
                    "custom_topic_id": custom_topic_id,
                    "topic_id": topic_id,
                }
                for topic_id in dict.fromkeys(topic_ids)
            ]
        )
        .prefix_with("IGNORE")
    )
    result = await session.execute(statement)
    return max(result.rowcount or 0, 0)


async def list_custom_topic_topics(
    session: AsyncSession,
    custom_topic_id: int,
) -> list[m.Topic]:
    result = await session.scalars(
        select(m.Topic)
        .join(
            m.CustomTopicTopic,
            m.CustomTopicTopic.topic_id == m.Topic.id,
        )
        .where(m.CustomTopicTopic.custom_topic_id == custom_topic_id)
        .order_by(m.Topic.sort_order, m.Topic.id)
    )
    return list(result.all())


async def get_custom_topic_topic_ids(
    session: AsyncSession,
    custom_topic_ids: list[int],
) -> dict[int, set[int]]:
    if not custom_topic_ids:
        return {}
    result = await session.execute(
        select(
            m.CustomTopicTopic.custom_topic_id,
            m.CustomTopicTopic.topic_id,
        ).where(
            m.CustomTopicTopic.custom_topic_id.in_(custom_topic_ids)
        )
    )
    mapping: dict[int, set[int]] = {}
    for custom_topic_id, topic_id in result.all():
        mapping.setdefault(custom_topic_id, set()).add(topic_id)
    return mapping


async def insert_grouped_news_topics(
    session: AsyncSession,
    grouped_news_id: int,
    topic_ids: list[int],
) -> int:
    if not topic_ids:
        return 0
    statement = (
        mysql_insert(m.GroupedNewsTopic)
        .values(
            [
                {
                    "grouped_news_id": grouped_news_id,
                    "topic_id": topic_id,
                    "method": "inherited_from_site",
                }
                for topic_id in dict.fromkeys(topic_ids)
            ]
        )
        .prefix_with("IGNORE")
    )
    result = await session.execute(statement)
    return max(result.rowcount or 0, 0)


async def list_grouped_news_topics(
    session: AsyncSession,
    grouped_news_id: int,
) -> list[m.GroupedNewsTopic]:
    result = await session.scalars(
        select(m.GroupedNewsTopic)
        .where(m.GroupedNewsTopic.grouped_news_id == grouped_news_id)
        .order_by(m.GroupedNewsTopic.topic_id)
    )
    return list(result.all())


async def get_grouped_news_topics_bulk(
    session: AsyncSession,
    grouped_news_ids: list[int],
) -> dict[int, set[int]]:
    if not grouped_news_ids:
        return {}
    result = await session.execute(
        select(
            m.GroupedNewsTopic.grouped_news_id,
            m.GroupedNewsTopic.topic_id,
        ).where(m.GroupedNewsTopic.grouped_news_id.in_(grouped_news_ids))
    )
    mapping: dict[int, set[int]] = {}
    for grouped_news_id, topic_id in result.all():
        mapping.setdefault(grouped_news_id, set()).add(topic_id)
    return mapping


async def list_grouped_news_custom_topics_for_scope(
    session: AsyncSession,
    grouped_news_ids: list[int],
    custom_topic_ids: list[int],
) -> list[m.GroupedNewsCustomTopic]:
    if not grouped_news_ids or not custom_topic_ids:
        return []
    result = await session.scalars(
        select(m.GroupedNewsCustomTopic).where(
            m.GroupedNewsCustomTopic.grouped_news_id.in_(grouped_news_ids),
            m.GroupedNewsCustomTopic.custom_topic_id.in_(custom_topic_ids),
        )
    )
    return list(result.all())


async def delete_stale_grouped_news_custom_topics(
    session: AsyncSession,
    custom_topic_id: int,
    topic_version: int,
    matcher_version: str,
) -> int:
    result = await session.execute(
        delete(m.GroupedNewsCustomTopic).where(
            m.GroupedNewsCustomTopic.custom_topic_id == custom_topic_id,
            or_(
                m.GroupedNewsCustomTopic.topic_version < topic_version,
                m.GroupedNewsCustomTopic.matcher_version.is_(None),
                m.GroupedNewsCustomTopic.matcher_version != matcher_version,
            ),
        )
    )
    return result.rowcount or 0


async def delete_grouped_news_custom_topics_for_pairs(
    session: AsyncSession,
    pairs: list[tuple[int, int]],
) -> int:
    deleted = 0
    for grouped_news_id, custom_topic_id in pairs:
        result = await session.execute(
            delete(m.GroupedNewsCustomTopic).where(
                m.GroupedNewsCustomTopic.grouped_news_id == grouped_news_id,
                m.GroupedNewsCustomTopic.custom_topic_id == custom_topic_id,
            )
        )
        deleted += result.rowcount or 0
    return deleted


async def upsert_grouped_news_custom_topics(
    session: AsyncSession,
    rows: list[dict],
) -> int:
    if not rows:
        return 0
    statement = mysql_insert(m.GroupedNewsCustomTopic).values(rows)
    statement = statement.on_duplicate_key_update(
        relevance=statement.inserted.relevance,
        confidence=statement.inserted.confidence,
        reason=statement.inserted.reason,
        matcher=statement.inserted.matcher,
        topic_version=statement.inserted.topic_version,
        matcher_version=statement.inserted.matcher_version,
        decided_at=statement.inserted.decided_at,
    )
    result = await session.execute(statement)
    return max(result.rowcount or 0, 0)


async def list_grouped_news_custom_topics(
    session: AsyncSession,
    grouped_news_id: int,
) -> list[m.GroupedNewsCustomTopic]:
    result = await session.scalars(
        select(m.GroupedNewsCustomTopic)
        .where(
            m.GroupedNewsCustomTopic.grouped_news_id == grouped_news_id
        )
        .order_by(m.GroupedNewsCustomTopic.custom_topic_id)
    )
    return list(result.all())


__all__ = [
    "CustomTopicLimitExceeded",
    "CustomTopicTemplateExists",
    "list_channels_with_active_custom_topics",
    "list_broad_topics",
    "get_custom_topics_last_match",
    "add_custom_topic_feedback",
    "get_custom_topic",
    "list_custom_topics",
    "list_active_custom_topics",
    "create_custom_topic",
    "update_custom_topic",
    "set_custom_topic_status",
    "delete_custom_topic",
    "set_custom_topic_topics",
    "list_custom_topic_topics",
    "get_custom_topic_topic_ids",
    "insert_grouped_news_topics",
    "list_grouped_news_topics",
    "get_grouped_news_topics_bulk",
    "list_grouped_news_custom_topics_for_scope",
    "delete_stale_grouped_news_custom_topics",
    "delete_grouped_news_custom_topics_for_pairs",
    "upsert_grouped_news_custom_topics",
    "list_grouped_news_custom_topics",
]

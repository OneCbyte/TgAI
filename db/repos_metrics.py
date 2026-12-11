from datetime import datetime, timedelta

from sqlalchemy import case, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from db import models as m
from db.repos_content import (
    count_fresh_grouped_news_for_channel,
    get_visible_source_ids,
)
from db.session import utcnow


def _cutoff(days: int) -> datetime:
    return utcnow() - timedelta(days=days)


async def get_channel_topic_post_counts(
    session: AsyncSession,
    channel_id: int,
    days: int = 7,
) -> list[dict]:
    posts_count = func.count(func.distinct(m.Publication.id)).label("posts")
    rows = await session.execute(
        select(
            m.Topic.code,
            m.Topic.name_ru,
            posts_count,
        )
        .select_from(m.Publication)
        .join(m.Draft, m.Draft.id == m.Publication.draft_id)
        .join(m.GroupedNews, m.GroupedNews.id == m.Draft.grouped_news_id)
        .join(
            m.GroupedNewsTopic,
            m.GroupedNewsTopic.grouped_news_id == m.GroupedNews.id,
        )
        .join(m.Topic, m.Topic.id == m.GroupedNewsTopic.topic_id)
        .where(
            m.Draft.channel_id == channel_id,
            m.Publication.status == "sent",
            m.Publication.created_at >= _cutoff(days),
        )
        .group_by(m.Topic.code, m.Topic.name_ru)
        .order_by(posts_count.desc(), m.Topic.name_ru)
    )
    return [
        {
            "code": code,
            "name": name,
            "count": int(count),
        }
        for code, name, count in rows.all()
    ]


async def get_channel_decision_counts(
    session: AsyncSession,
    channel_id: int,
    days: int = 7,
) -> dict:
    rows = await session.execute(
        select(m.Draft.status, func.count(m.Draft.id))
        .where(
            m.Draft.channel_id == channel_id,
            m.Draft.decided_at.is_not(None),
            m.Draft.decided_at >= _cutoff(days),
            m.Draft.status.in_(("approved", "rejected", "published")),
        )
        .group_by(m.Draft.status)
    )
    counts = {status: int(count) for status, count in rows.all()}
    return {
        "approved": counts.get("approved", 0) + counts.get("published", 0),
        "rejected": counts.get("rejected", 0),
    }


async def get_last_topic_match_at(
    session: AsyncSession,
    channel_id: int,
) -> datetime | None:
    all_topic_selected = await session.scalar(
        select(m.ChannelTopic.channel_id)
        .join(m.Topic, m.Topic.id == m.ChannelTopic.topic_id)
        .where(
            m.ChannelTopic.channel_id == channel_id,
            m.Topic.code == "all",
        )
        .limit(1)
    )
    if all_topic_selected:
        broad_match_at = await session.scalar(
            select(func.max(m.GroupedNews.created_at))
        )
    else:
        broad_match_at = await session.scalar(
            select(func.max(m.GroupedNews.created_at))
            .join(
                m.GroupedNewsTopic,
                m.GroupedNewsTopic.grouped_news_id == m.GroupedNews.id,
            )
            .join(
                m.ChannelTopic,
                m.ChannelTopic.topic_id == m.GroupedNewsTopic.topic_id,
            )
            .where(m.ChannelTopic.channel_id == channel_id)
        )
    custom_match_at = await session.scalar(
        select(func.max(m.GroupedNewsCustomTopic.decided_at))
        .join(
            m.CustomTopic,
            m.CustomTopic.id == m.GroupedNewsCustomTopic.custom_topic_id,
        )
        .where(m.CustomTopic.channel_id == channel_id)
    )
    matches = [
        value
        for value in (broad_match_at, custom_match_at)
        if value is not None
    ]
    return max(matches) if matches else None


async def get_channel_event_quality_metrics(
    session: AsyncSession,
    channel_id: int,
    days: int = 7,
) -> dict:
    visible_source_ids = await get_visible_source_ids(session, channel_id)
    if not visible_source_ids:
        return {
            "events": 0,
            "avg_sources": 0.0,
            "multi_source_events": 0,
            "multi_source_share": 0.0,
            "unmatched": 0,
        }

    cutoff = _cutoff(days)
    source_counts = (
        select(
            m.GroupedNews.id.label("grouped_news_id"),
            func.count(
                func.distinct(m.GroupedNewsSource.source_id)
            ).label("source_count"),
        )
        .join(
            m.GroupedNewsSource,
            m.GroupedNewsSource.grouped_news_id == m.GroupedNews.id,
        )
        .where(
            m.GroupedNews.created_at >= cutoff,
            m.GroupedNewsSource.source_id.in_(visible_source_ids),
        )
        .group_by(m.GroupedNews.id)
        .subquery()
    )
    events, avg_sources, multi_source_events = (
        await session.execute(
            select(
                func.count(source_counts.c.grouped_news_id),
                func.avg(source_counts.c.source_count),
                func.sum(
                    case(
                        (source_counts.c.source_count >= 2, 1),
                        else_=0,
                    )
                ),
            )
        )
    ).one()
    events = int(events or 0)
    multi_source_events = int(multi_source_events or 0)

    visible_source = exists(
        select(m.GroupedNewsSource.id).where(
            m.GroupedNewsSource.grouped_news_id == m.GroupedNews.id,
            m.GroupedNewsSource.source_id.in_(visible_source_ids),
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
    unmatched = await session.scalar(
        select(func.count(m.GroupedNews.id)).where(
            m.GroupedNews.created_at >= cutoff,
            visible_source,
            ~or_(all_topic_selected, broad_match, custom_match),
        )
    )

    return {
        "events": events,
        "avg_sources": round(float(avg_sources or 0.0), 2),
        "multi_source_events": multi_source_events,
        "multi_source_share": (
            multi_source_events / events if events else 0.0
        ),
        "unmatched": int(unmatched or 0),
    }


async def count_channel_event_queue(
    session: AsyncSession,
    channel_id: int,
) -> int:
    """Visible, topic-matched, not-yet-consumed events for a channel."""

    return await count_fresh_grouped_news_for_channel(session, channel_id)


async def get_last_global_grouping_at(
    session: AsyncSession,
) -> datetime | None:
    return await session.scalar(select(func.max(m.GroupedNews.created_at)))


async def get_channel_queue_and_output_metrics(
    session: AsyncSession,
    channel_id: int,
) -> dict:
    queue = await count_fresh_grouped_news_for_channel(
        session,
        channel_id,
    )
    published_total = await session.scalar(
        select(m.Channel.posts_count).where(m.Channel.id == channel_id)
    )
    return {
        "queue": queue,
        "published_total": int(published_total or 0),
    }


async def get_custom_topic_metrics(
    session: AsyncSession,
    custom_topic_id: int,
    days: int = 7,
) -> dict:
    posts = await session.scalar(
        select(func.count(func.distinct(m.Publication.id)))
        .select_from(m.Publication)
        .join(m.Draft, m.Draft.id == m.Publication.draft_id)
        .join(
            m.GroupedNewsCustomTopic,
            m.GroupedNewsCustomTopic.grouped_news_id
            == m.Draft.grouped_news_id,
        )
        .where(
            m.GroupedNewsCustomTopic.custom_topic_id == custom_topic_id,
            m.Publication.status == "sent",
            m.Publication.created_at >= _cutoff(days),
        )
    )
    last_match_at = await session.scalar(
        select(func.max(m.GroupedNewsCustomTopic.decided_at)).where(
            m.GroupedNewsCustomTopic.custom_topic_id == custom_topic_id
        )
    )
    return {
        "posts": int(posts or 0),
        "last_match_at": last_match_at,
    }


async def get_custom_topic_quality_metrics(
    session: AsyncSession,
    custom_topic_id: int,
    channel_id: int,
) -> dict:
    matches = await session.scalar(
        select(func.count(m.GroupedNewsCustomTopic.id)).where(
            m.GroupedNewsCustomTopic.custom_topic_id == custom_topic_id
        )
    )
    irrelevant = await session.scalar(
        select(func.count(m.CustomTopicFeedback.id)).where(
            m.CustomTopicFeedback.custom_topic_id == custom_topic_id,
            m.CustomTopicFeedback.label == "irrelevant",
        )
    )
    last_match_at = await session.scalar(
        select(func.max(m.GroupedNewsCustomTopic.decided_at)).where(
            m.GroupedNewsCustomTopic.custom_topic_id == custom_topic_id
        )
    )
    delivered = await session.scalar(
        select(
            func.count(
                func.distinct(m.ConsumptionJournal.grouped_news_id)
            )
        )
        .select_from(m.ConsumptionJournal)
        .join(
            m.GroupedNewsCustomTopic,
            m.GroupedNewsCustomTopic.grouped_news_id
            == m.ConsumptionJournal.grouped_news_id,
        )
        .where(
            m.ConsumptionJournal.channel_id == channel_id,
            m.GroupedNewsCustomTopic.custom_topic_id == custom_topic_id,
        )
    )
    return {
        "matches": int(matches or 0),
        "irrelevant": int(irrelevant or 0),
        "last_match_at": last_match_at,
        "delivered": int(delivered or 0),
    }


async def record_llm_usage(
    session: AsyncSession,
    *,
    purpose: str,
    model: str | None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    total_tokens: int = 0,
    channel_id: int | None = None,
) -> None:
    prompt_tokens = max(int(prompt_tokens or 0), 0)
    completion_tokens = max(int(completion_tokens or 0), 0)
    total_tokens = max(int(total_tokens or 0), 0)
    if not total_tokens:
        total_tokens = prompt_tokens + completion_tokens
    session.add(
        m.LlmUsage(
            channel_id=channel_id,
            purpose=purpose,
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            created_at=utcnow(),
        )
    )
    await session.flush()


async def get_llm_usage_summary(
    session: AsyncSession,
    *,
    days: int = 7,
    channel_id: int | None = None,
) -> dict:
    conditions = [m.LlmUsage.created_at >= _cutoff(days)]
    if channel_id is not None:
        conditions.append(m.LlmUsage.channel_id == channel_id)
    tokens, calls = (
        await session.execute(
            select(
                func.coalesce(func.sum(m.LlmUsage.total_tokens), 0),
                func.count(m.LlmUsage.id),
            ).where(*conditions)
        )
    ).one()
    return {
        "tokens": int(tokens or 0),
        "calls": int(calls or 0),
    }


async def get_channel_metrics(
    session: AsyncSession,
    channel_id: int,
    days: int = 7,
) -> dict:
    topic_posts = await get_channel_topic_post_counts(
        session,
        channel_id,
        days,
    )
    decisions = await get_channel_decision_counts(
        session,
        channel_id,
        days,
    )
    last_match_at = await get_last_topic_match_at(session, channel_id)
    output = await get_channel_queue_and_output_metrics(
        session,
        channel_id,
    )
    quality = await get_channel_event_quality_metrics(
        session,
        channel_id,
        days,
    )
    usage = await get_llm_usage_summary(
        session,
        days=days,
        channel_id=channel_id,
    )
    return {
        "topic_posts": topic_posts,
        "approved": decisions["approved"],
        "rejected": decisions["rejected"],
        "last_match_at": last_match_at,
        "queue": output["queue"],
        "published_total": output["published_total"],
        "events": quality["events"],
        "avg_sources": quality["avg_sources"],
        "multi_source_events": quality["multi_source_events"],
        "multi_source_share": quality["multi_source_share"],
        "unmatched": quality["unmatched"],
        "llm_tokens": usage["tokens"],
        "llm_calls": usage["calls"],
    }


__all__ = [
    "count_channel_event_queue",
    "get_channel_decision_counts",
    "get_channel_event_quality_metrics",
    "get_channel_metrics",
    "get_channel_queue_and_output_metrics",
    "get_channel_topic_post_counts",
    "get_custom_topic_metrics",
    "get_custom_topic_quality_metrics",
    "get_last_global_grouping_at",
    "get_last_topic_match_at",
    "get_llm_usage_summary",
    "record_llm_usage",
]

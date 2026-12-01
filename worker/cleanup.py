from datetime import datetime, timedelta

from db import repos
from db.session import utcnow
from worker.generation import is_quiet_now


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def _source_images(source, fallback: dict) -> list[str]:
    candidates = source.image_urls or fallback.get("image_urls") or []
    if isinstance(candidates, str):
        candidates = [candidates]
    if not candidates and fallback.get("image_url"):
        candidates = [fallback["image_url"]]
    return [url for url in candidates if isinstance(url, str) and url]


def _channel_reason(channel: dict) -> str:
    if channel["sleep_enabled"]:
        return "sleep"
    info = {
        "quiet_enabled": channel["quiet_enabled"],
        "quiet_from": channel["quiet_from"],
        "quiet_to": channel["quiet_to"],
        "timezone": channel["timezone"],
    }
    if is_quiet_now(info):
        return "quiet_hours"
    return "unprocessed"


async def archive_expired_grouped_news(
    session,
    *,
    limit: int = repos.TTL_CLEANUP_BATCH,
) -> dict[str, int]:
    groups = await repos.get_expired_grouped_news(session, limit=limit)
    if not groups:
        return {
            "expired_groups": 0,
            "buffered_groups": 0,
            "deleted_news": 0,
            "deleted_groups": 0,
        }

    group_ids = [group.id for group in groups]
    topic_ids = sorted({group.topic_id for group in groups})

    sources = await repos.get_grouped_news_sources_bulk(session, group_ids)
    sources_by_group: dict[int, list] = {}
    for source in sources:
        sources_by_group.setdefault(source.grouped_news_id, []).append(source)

    consumed = await repos.get_group_consumption_channel_ids(session, group_ids)
    draft_channels = await repos.get_group_draft_channel_ids(session, group_ids)
    active_channels = await repos.get_active_topic_channels(session, topic_ids)

    fallback_ids = sorted(
        {
            source.news_item_id
            for source in sources
            if source.news_item_id is not None
            and (not source.body or not source.image_urls)
        }
    )
    fallbacks = await repos.get_news_item_fallbacks(session, fallback_ids)

    now = utcnow()
    buffer_rows: list[dict] = []
    for group in groups:
        group_sources = sources_by_group.get(group.id, [])
        if not group_sources:
            continue

        channels = active_channels.get(group.topic_id, [])
        already_consumed = consumed.get(group.id, set()) | draft_channels.get(
            group.id, set()
        )
        missing = [
            channel
            for channel in channels
            if channel["channel_id"] not in already_consumed
        ]
        if not missing:
            continue

        source_payload: list[dict] = []
        image_urls: list[str] = []
        for source in group_sources:
            fallback = fallbacks.get(source.news_item_id or 0, {})
            images = _source_images(source, fallback)
            for image_url in images:
                if image_url not in image_urls:
                    image_urls.append(image_url)
            source_payload.append(
                {
                    "source_name": source.source_name,
                    "title": source.title,
                    "body": (
                        source.body
                        or fallback.get("body")
                        or fallback.get("snippet")
                        or source.title
                    ),
                    "url": source.url,
                    "published_at": _iso(source.published_at),
                    "position": source.position,
                    "image_urls": images,
                }
            )

        reasons = {
            str(channel["channel_id"]): _channel_reason(channel)
            for channel in missing
        }
        unique_reasons = set(reasons.values())
        reason = next(iter(unique_reasons)) if len(unique_reasons) == 1 else "mixed"

        buffer_rows.append(
            {
                "origin_grouped_news_id": group.id,
                "topic_id": group.topic_id,
                "title": group.title,
                "sources": source_payload,
                "image_urls": image_urls or None,
                "channel_ids": [channel["channel_id"] for channel in missing],
                "channel_reasons": reasons,
                "reason": reason,
                "status": "buffered",
                "created_at": group.created_at,
                "buffered_at": now,
                "expires_at": now
                + timedelta(hours=repos.GROUPED_NEWS_BUFFER_TTL_HOURS),
                "consumed_at": None,
            }
        )

    buffered = await repos.insert_grouped_news_buffer(session, buffer_rows)
    deleted_news = await repos.delete_news_items_for_groups(session, group_ids)
    deleted_groups = await repos.delete_grouped_news_by_ids(session, group_ids)
    return {
        "expired_groups": len(groups),
        "buffered_groups": buffered,
        "deleted_news": deleted_news,
        "deleted_groups": deleted_groups,
    }

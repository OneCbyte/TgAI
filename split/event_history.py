from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def build_event_history_payload(
    item_ids: list[int],
    items_by_id: dict[int, dict],
) -> dict[str, Any] | None:
    """Pick the earliest source item and build the append-only history row."""

    best_item = None
    best_key = None
    for position, item_id in enumerate(item_ids):
        item = items_by_id.get(item_id)
        if item is None:
            continue
        published_at = item.get("published_at")
        sort_value = _utc_datetime(published_at)
        key = (
            sort_value is None,
            sort_value or datetime.max.replace(tzinfo=timezone.utc),
            position,
        )
        if best_key is None or key < best_key:
            best_key = key
            best_item = item
    if best_item is None:
        return None

    source_id = best_item.get("source_id")
    external_id = best_item.get("external_id")
    if source_id is None or external_id is None:
        return None

    return {
        "anchor_key": f"{source_id}:{external_id}",
        "snippet": best_item.get("snippet"),
        "url": best_item.get("url"),
    }


def _utc_datetime(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


__all__ = ["build_event_history_payload"]

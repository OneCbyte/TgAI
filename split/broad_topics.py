from __future__ import annotations


def collect_inherited_topic_ids(
    item_ids: list[int],
    items_by_id: dict[int, dict],
    source_kinds: dict[int, str],
    topic_codes: dict[int, str],
) -> list[int]:
    """Return broad topic ids inherited from site sources.

    Telegram sources and the synthetic ``all`` topic do not produce broad
    labels. The result is de-duplicated and stable for insertion.
    """

    topic_ids: set[int] = set()
    for item_id in item_ids:
        item = items_by_id.get(item_id)
        if item is None:
            continue
        source_id = item.get("source_id")
        topic_id = item.get("topic_id")
        if source_id is None or topic_id is None:
            continue
        if source_kinds.get(int(source_id)) != "site":
            continue
        if topic_codes.get(int(topic_id)) == "all":
            continue
        topic_ids.add(int(topic_id))
    return sorted(topic_ids)


__all__ = ["collect_inherited_topic_ids"]

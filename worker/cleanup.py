from db import repos


async def cleanup_expired_grouped_news(
    session,
    *,
    limit: int = repos.TTL_CLEANUP_BATCH,
) -> dict[str, int]:
    """Delete expired grouped news and their source news items.

    The old grouped-news buffer was never read by generation, so expired
    groups are now removed directly instead of being archived.
    """

    groups = await repos.get_expired_grouped_news(session, limit=limit)
    if not groups:
        return {
            "expired_groups": 0,
            "deleted_news": 0,
            "deleted_groups": 0,
        }

    group_ids = [group.id for group in groups]
    deleted_news = await repos.delete_news_items_for_groups(session, group_ids)
    deleted_groups = await repos.delete_grouped_news_by_ids(session, group_ids)
    return {
        "expired_groups": len(groups),
        "deleted_news": deleted_news,
        "deleted_groups": deleted_groups,
    }


__all__ = ["cleanup_expired_grouped_news"]

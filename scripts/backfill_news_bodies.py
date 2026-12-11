"""Backfill missing article bodies for legacy news rows.

Fetches article pages for news_items with an empty body and copies the text
into grouped_news_sources. Optionally removes stale pending drafts for the
repaired groups so they can be generated again.
"""

import argparse
import asyncio

import aiohttp
from sqlalchemy import delete, func, or_, select, update

from db import models as m
from db.session import make_engine, make_session_factory
from parsers.lenta import USER_AGENT, LentaParser


async def backfill(
    session_factory,
    *,
    limit: int = 200,
    purge_pending_drafts: bool = False,
    news_ids: list[int] | None = None,
) -> dict[str, int]:
    parser = LentaParser()
    stats = {
        "checked": 0,
        "updated": 0,
        "failed": 0,
        "sources_updated": 0,
        "drafts_deleted": 0,
    }
    async with session_factory() as session:
        statement = select(m.NewsItem).where(
            or_(
                m.NewsItem.body.is_(None),
                m.NewsItem.body == "",
                func.char_length(m.NewsItem.body) < 200,
            ),
            m.NewsItem.url.is_not(None),
        )
        if news_ids:
            statement = statement.where(m.NewsItem.id.in_(news_ids))
        items = list(
            (await session.scalars(statement.limit(limit))).all()
        )
        stats["checked"] = len(items)

    if not items:
        return stats

    fetched: dict[int, str] = {}
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=20),
        headers={"User-Agent": USER_AGENT},
    ) as client:
        semaphore = asyncio.Semaphore(5)

        async def fetch(item):
            async with semaphore:
                body = await parser._fetch_article_body(client, item.url)
            if body:
                fetched[item.id] = body

        await asyncio.gather(
            *(fetch(item) for item in items),
            return_exceptions=True,
        )

    stats["failed"] = len(items) - len(fetched)
    if not fetched:
        return stats

    async with session_factory() as session:
        for item_id, body in fetched.items():
            await session.execute(
                update(m.NewsItem)
                .where(m.NewsItem.id == item_id)
                .values(body=body)
            )
        stats["updated"] = len(fetched)

        result = await session.execute(
            update(m.GroupedNewsSource)
            .where(
                (m.GroupedNewsSource.body.is_(None))
                | (m.GroupedNewsSource.body == ""),
                m.GroupedNewsSource.news_item_id.in_(fetched),
            )
            .values(
                body=select(m.NewsItem.body)
                .where(m.NewsItem.id == m.GroupedNewsSource.news_item_id)
                .scalar_subquery()
            )
        )
        stats["sources_updated"] = int(result.rowcount or 0)

        if purge_pending_drafts:
            group_ids = select(m.NewsItem.grouped_news_id).where(
                m.NewsItem.id.in_(fetched),
                m.NewsItem.grouped_news_id.is_not(None),
            )
            result = await session.execute(
                delete(m.Draft).where(
                    m.Draft.status == "pending",
                    m.Draft.grouped_news_id.in_(group_ids),
                )
            )
            stats["drafts_deleted"] = int(result.rowcount or 0)

        await session.commit()

    return stats


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--purge-pending-drafts", action="store_true")
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Подтвердить удаление pending-черновиков.",
    )
    parser.add_argument(
        "--news-id",
        action="append",
        type=int,
        default=None,
        help="Backfill only the selected news_items.id (repeatable)",
    )
    args = parser.parse_args()
    if args.purge_pending_drafts and not args.yes:
        print(
            "Удаление pending-черновиков требует --yes. "
            "Без него backfill только обновит тексты."
        )
        raise SystemExit(2)

    engine = make_engine()
    session_factory = make_session_factory(engine)
    try:
        stats = await backfill(
            session_factory,
            limit=args.limit,
            purge_pending_drafts=args.purge_pending_drafts,
            news_ids=args.news_id,
        )
        print(stats)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

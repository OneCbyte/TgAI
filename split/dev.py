from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from contracts.clusters import cluster_fingerprint
from contracts.interfaces import Split
from db import repos
from parsers.lenta import LentaParser


PARSERS = {
    "lenta": LentaParser,
}


class DevSplit(Split):
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        parsers: dict | None = None,
    ) -> None:
        self.session_factory = session_factory
        registry = parsers or PARSERS
        self.parsers = {
            source_code: parser_factory()
            for source_code, parser_factory in registry.items()
        }

    async def collect(self, topic_code: str) -> int:
        canonical = repos.resolve_topic_code(topic_code)
        async with self.session_factory() as session:
            mappings = await repos.list_topic_sources(session, canonical)
            new_count = 0
            for mapping in mappings:
                if not mapping["is_active"]:
                    continue
                parser = self.parsers.get(mapping["source_code"])
                if parser is None:
                    continue
                items = await parser.get_news(
                    canonical,
                    rubric_code=mapping["rubric_code"],
                    size=20,
                )
                for item in items:
                    if await repos.upsert_news_item(session, item):
                        new_count += 1

            await session.commit()
            return new_count

    async def cluster(self, topic_code: str) -> int:
        canonical = repos.resolve_topic_code(topic_code)
        async with self.session_factory() as session:
            rows = await repos.get_new_items(session, canonical)

            count = 0
            for row in rows:
                fingerprint = cluster_fingerprint(canonical, [row.external_id])
                cluster_id = await repos.insert_cluster(
                    session,
                    canonical,
                    fingerprint,
                    summary=row.title,
                )
                if cluster_id is not None:
                    await repos.mark_items_clustered(session, [row.id], cluster_id)
                    count += 1

            await session.commit()
            return count


__all__ = ["DevSplit", "PARSERS"]

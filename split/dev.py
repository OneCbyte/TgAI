from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from contracts.clusters import cluster_fingerprint
from contracts.interfaces import Split
from db import repos
from parsers.lenta_dev import LentaDevParser


class DevSplit(Split):
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.session_factory = session_factory
        self.parser = LentaDevParser()

    async def collect(self, topic_code: str) -> int:
        async with self.session_factory() as session:
            topic = await repos.get_topic_by_code(session, topic_code)
            bloc = topic.lenta_rubric if topic and topic.lenta_rubric else "0"
            items = await self.parser.get_news(topic_code, bloc=bloc, size=20)

            new_count = 0
            for item in items:
                if await repos.upsert_news_item(session, item):
                    new_count += 1

            await session.commit()
            return new_count

    async def cluster(self, topic_code: str) -> int:
        async with self.session_factory() as session:
            rows = await repos.get_new_items(session, topic_code)

            count = 0
            for row in rows:
                fingerprint = cluster_fingerprint(topic_code, [row.external_id])
                cluster_id = await repos.insert_cluster(
                    session,
                    topic_code,
                    fingerprint,
                    summary=row.title,
                )
                if cluster_id is not None:
                    await repos.mark_items_clustered(session, [row.id], cluster_id)
                    count += 1

            await session.commit()
            return count


__all__ = ["DevSplit"]

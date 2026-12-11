from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from contracts.clusters import group_fingerprint
from contracts.interfaces import Split
from db import repos
from parsers.registry import PARSERS, create_parser
from split.broad_topics import collect_inherited_topic_ids
from split.event_history import build_event_history_payload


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

    async def collect(self, source_id: int) -> int:
        async with self.session_factory() as session:
            source = await repos.get_source_by_id(session, source_id)
            if source is None or not source.is_enabled:
                return 0
            source_code = source.code
            source_kind = source.kind
            source_config = dict(source.config or {})
            rubrics = await repos.list_source_rubrics(session, source_id)
            telegram_source = None
            if source_kind == "telegram":
                telegram_source = await repos.get_telegram_source(
                    session,
                    source_id,
                )

        if source_kind == "telegram" and telegram_source is None:
            # Legacy Telegram rows may lack telegram_sources details. Skip
            # them without failing the collector on every tick.
            async with self.session_factory() as session:
                await repos.update_source_last_parsed(session, source_id)
                await session.commit()
            return 0

        items = []
        new_cursor = None
        if source_kind == "site":
            parser = self.parsers.get(source_code)
            if parser is None:
                return 0
            for rubric in rubrics:
                items.extend(
                    await parser.get_news(
                        rubric["topic_code"],
                        rubric_code=rubric["rubric_code"],
                        size=20,
                    )
                )
        elif source_kind == "telegram":
            parser = self.parsers.get(source_code)
            if parser is None:
                if telegram_source is not None:
                    source_config.setdefault(
                        "channel_id",
                        telegram_source.tg_channel_id,
                    )
                    source_config.setdefault(
                        "username",
                        telegram_source.username,
                    )
                    source_config.setdefault(
                        "title",
                        telegram_source.title,
                    )
                    source_config.setdefault(
                        "last_message_id",
                        telegram_source.last_message_id,
                    )
                parser = create_parser(
                    source_code,
                    kind="telegram",
                    config=source_config,
                )
            if parser is None:
                return 0
            last_message_id = (
                telegram_source.last_message_id
                if telegram_source is not None
                else None
            )
            items, new_cursor = await parser.fetch_after(last_message_id)
        else:
            return 0

        async with self.session_factory() as session:
            new_count = 0
            for item in items:
                if await repos.upsert_news_item(session, item):
                    new_count += 1
            await repos.update_source_last_parsed(session, source_id)
            if source_kind == "telegram":
                await repos.update_telegram_source_cursor(
                    session,
                    source_id,
                    new_cursor,
                )
            await session.commit()
            return new_count

    async def cluster(self) -> int:
        async with self.session_factory() as session:
            rows = await repos.get_new_items(
                session,
                limit=repos.GROUPING_MAX_ITEMS,
            )
            topic_codes = await repos.get_topic_codes(session)
            source_kinds = await repos.get_source_kinds(session)

            count = 0
            processed_item_ids: list[int] = []
            for row in rows:
                topic_code = topic_codes.get(row.topic_id) or "all"
                fingerprint = group_fingerprint([row.external_id])
                grouped_news_id = await repos.insert_grouped_news(
                    session,
                    topic_code,
                    fingerprint,
                    title=row.title,
                )
                created_new = grouped_news_id is not None
                if grouped_news_id is None:
                    existing = await repos.get_grouped_news_by_fingerprint(
                        session,
                        fingerprint,
                    )
                    if existing is None:
                        continue
                    grouped_news_id = existing.id
                    await repos.extend_grouped_news_expiry(
                        session,
                        grouped_news_id,
                    )
                await repos.insert_grouped_news_source(
                    session,
                    grouped_news_id,
                    row,
                    position=0,
                )
                if created_new:
                    item_data = {
                        "source_id": row.source_id,
                        "external_id": row.external_id,
                        "topic_id": row.topic_id,
                        "published_at": row.published_at,
                        "snippet": row.snippet,
                        "url": row.url,
                    }
                    history = build_event_history_payload(
                        [row.id],
                        {row.id: item_data},
                    )
                    if history is not None:
                        await repos.insert_event_history(
                            session,
                            grouped_news_id=grouped_news_id,
                            title=row.title,
                            **history,
                        )
                    inherited_topics = collect_inherited_topic_ids(
                        [row.id],
                        {row.id: item_data},
                        source_kinds,
                        topic_codes,
                    )
                    if inherited_topics:
                        await repos.insert_grouped_news_topics(
                            session,
                            grouped_news_id,
                            inherited_topics,
                        )
                processed_item_ids.append(row.id)
                count += 1

            await repos.delete_news_items(session, processed_item_ids)
            await session.commit()
            return count


__all__ = ["DevSplit", "PARSERS"]

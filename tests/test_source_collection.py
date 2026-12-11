import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import delete, select

from contracts.news import NewsItem
from db import models as m
from db import repos
from db.session import utcnow
from split.dev import DevSplit


class FakeTelegramParser:
    def __init__(self) -> None:
        self.cursor = None
        self.calls = []

    async def fetch_after(self, last_message_id, *, limit=None):
        self.calls.append((last_message_id, limit))
        self.cursor = last_message_id
        return [
            NewsItem(
                source_code=self.source_code,
                external_id="123:42",
                topic_code=None,
                title="Telegram news",
                published_at=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
                fetched_at=utcnow(),
            )
        ], 42

    source_code = ""


@pytest.mark.asyncio
async def test_dev_split_collects_telegram_source_and_cursor(session_factory):
    code = f"tg_test_{uuid.uuid4().hex[:12]}"
    async with session_factory() as session:
        source = m.Source(
            code=code,
            display_name="Telegram test",
            kind="telegram",
            poll_interval_sec=300,
            is_enabled=1,
        )
        session.add(source)
        await session.flush()
        source_id = source.id
        telegram_source = m.TelegramSource(
            source_id=source_id,
            tg_channel_id=-1001234567890,
            username="telegram_test",
            title="Telegram test",
            last_message_id=41,
        )
        session.add(telegram_source)
        await session.commit()

    fake = FakeTelegramParser()
    fake.source_code = code
    split = DevSplit(
        session_factory,
        parsers={code: lambda: fake},
    )

    assert await split.collect(source_id) == 1
    assert fake.cursor == 41

    async with session_factory() as session:
        refreshed_source = await repos.get_source_by_id(session, source_id)
        refreshed_telegram = await repos.get_telegram_source(session, source_id)
        news_count = await session.scalar(
            select(m.NewsItem.id).where(
                m.NewsItem.external_id == "123:42"
            )
        )

        assert refreshed_source is not None
        assert refreshed_source.last_parsed_at is not None
        assert refreshed_telegram is not None
        assert refreshed_telegram.last_message_id == 42
        assert news_count is not None

        await session.execute(
            delete(m.NewsItem).where(m.NewsItem.external_id == "123:42")
        )
        await session.execute(
            delete(m.NewsSeen).where(m.NewsSeen.source_id == source_id)
        )
        await session.execute(
            delete(m.TelegramSource).where(m.TelegramSource.source_id == source_id)
        )
        await session.execute(delete(m.Source).where(m.Source.id == source_id))
        await session.commit()

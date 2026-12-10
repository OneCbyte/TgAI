from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, update

from bot import handlers_queue
from db import models as m
from db import repos
from db.session import utcnow
from datetime import timedelta


async def _attach_lenta_source(session, grouped_news_id: int) -> None:
    source_id = await session.scalar(
        select(m.Source.id).where(m.Source.code == "lenta")
    )
    assert source_id is not None
    await repos.insert_grouped_news_source_data(
        session,
        grouped_news_id=grouped_news_id,
        news_item_id=None,
        source_id=source_id,
        source_name="Lenta.ru",
        title="Source",
        body="Body",
        url="https://example.test/source",
        published_at=None,
        position=0,
    )


@pytest.mark.asyncio
async def test_clear_generation_queue_only_current_channel(
    session_factory,
    make_channel,
    make_grouped_news,
):
    async with session_factory() as session:
        first = await make_channel(
            session,
            tg_user_id=950001,
            tg_channel_id=-100950000001,
        )
        second = await make_channel(
            session,
            tg_user_id=950002,
            tg_channel_id=-100950000002,
        )
        await repos.set_channel_topics(session, first.id, ["russia"])
        await repos.set_channel_topics(session, second.id, ["russia"])

        queued = await make_grouped_news(session, title="Queue")
        consumed = await make_grouped_news(session, title="Consumed")
        expired = await make_grouped_news(session, title="Expired")
        for group in (queued, consumed, expired):
            await _attach_lenta_source(session, group.id)
        await repos.create_draft(session, first.id, consumed.id, "Draft")
        await session.execute(
            update(m.GroupedNews)
            .where(m.GroupedNews.id == expired.id)
            .values(expires_at=utcnow() - timedelta(seconds=1))
        )
        await session.commit()

        cleared = await repos.clear_generation_queue(session, first.id)
        await session.commit()

        consumption = await session.scalar(
            select(m.ConsumptionJournal).where(
                m.ConsumptionJournal.channel_id == first.id,
                m.ConsumptionJournal.grouped_news_id == queued.id,
            )
        )

    assert cleared == 1
    assert consumption is not None
    assert consumption.kind == "skipped"
    assert await _picked(session_factory, first.id) is None
    assert await _picked(session_factory, second.id) is not None


async def _picked(session_factory, channel_id: int):
    async with session_factory() as session:
        return await repos.pick_fresh_grouped_news(session, channel_id)


@pytest.mark.asyncio
async def test_clear_queue_command_clears_and_releases_lock(
    session_factory,
    make_channel,
    make_grouped_news,
    monkeypatch,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=950003,
            tg_channel_id=-100950000003,
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        group = await make_grouped_news(session, title="Command queue")
        await _attach_lenta_source(session, group.id)
        await session.commit()
        channel_id = channel.id

    arq = SimpleNamespace(
        set=AsyncMock(return_value=True),
        delete=AsyncMock(return_value=None),
        eval=AsyncMock(return_value=1),
    )
    monkeypatch.setattr(handlers_queue, "session_factory", session_factory)
    monkeypatch.setattr(
        handlers_queue,
        "get_arq",
        AsyncMock(return_value=arq),
    )
    message = SimpleNamespace(
        from_user=SimpleNamespace(
            id=950003,
            username="tester",
            first_name="Tester",
        ),
        chat=SimpleNamespace(id=950003),
        answer=AsyncMock(),
    )

    await handlers_queue.cmd_clear_queue(message)

    text = message.answer.await_args.args[0]
    assert "очередь очищена" in text
    assert "1" in text
    arq.set.assert_awaited_once()
    arq.eval.assert_awaited_once()
    assert arq.eval.await_args.args[2] == f"lock:channel:{channel_id}"


@pytest.mark.asyncio
async def test_clear_queue_command_reports_busy_lock(
    session_factory,
    make_channel,
    make_grouped_news,
    monkeypatch,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=950004,
            tg_channel_id=-100950000004,
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        group = await make_grouped_news(session, title="Busy queue")
        await _attach_lenta_source(session, group.id)
        await session.commit()
        channel_id = channel.id

    arq = SimpleNamespace(
        set=AsyncMock(return_value=None),
        delete=AsyncMock(return_value=None),
        eval=AsyncMock(return_value=0),
    )
    monkeypatch.setattr(handlers_queue, "session_factory", session_factory)
    monkeypatch.setattr(
        handlers_queue,
        "get_arq",
        AsyncMock(return_value=arq),
    )
    message = SimpleNamespace(
        from_user=SimpleNamespace(
            id=950004,
            username="tester",
            first_name="Tester",
        ),
        chat=SimpleNamespace(id=950004),
        answer=AsyncMock(),
    )

    await handlers_queue.cmd_clear_queue(message)

    assert "Генерация уже выполняется" in message.answer.await_args.args[0]
    async with session_factory() as session:
        assert await repos.pick_fresh_grouped_news(session, channel_id) is not None

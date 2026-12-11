from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import parsers.telegram as telegram_module
from parsers.telegram import TelegramParser
from worker.main import tick_collector


class FakeMessage:
    id = 1
    text = "Пост после паузы"
    date = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)


class FakeClient:
    def __init__(self):
        self.calls = 0

    async def iter_messages(self, entity, **kwargs):
        self.calls += 1
        yield FakeMessage()


@pytest.mark.asyncio
async def test_flood_gate_blocks_all_telegram_parsers(monkeypatch):
    clock = [1000.0]
    sleeps = []

    def fake_monotonic():
        return clock[0]

    async def fake_sleep(seconds):
        sleeps.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(
        telegram_module.time,
        "monotonic",
        fake_monotonic,
    )
    monkeypatch.setattr(
        telegram_module.asyncio,
        "sleep",
        fake_sleep,
    )
    telegram_module._FLOOD_GATE._blocked_until = 0
    try:
        await telegram_module._FLOOD_GATE.block(5)
        parser = TelegramParser(
            source_code="tg_flood",
            channel_id=1,
            client=FakeClient(),
        )

        items, _ = await parser.fetch_after(None)

        assert [item.title for item in items] == ["Пост после паузы"]
        assert sleeps == [5.0]
    finally:
        telegram_module._FLOOD_GATE._blocked_until = 0


@pytest.mark.asyncio
async def test_site_collection_continues_when_telegram_fails(
    session_factory,
    monkeypatch,
):
    telegram_source = SimpleNamespace(
        id=1,
        code="tg_broken",
        kind="telegram",
    )
    site_source = SimpleNamespace(
        id=2,
        code="lenta",
        kind="site",
    )
    split = SimpleNamespace(
        collect=AsyncMock(side_effect=[RuntimeError("TG unavailable"), 1]),
        cluster=AsyncMock(return_value=0),
    )
    monkeypatch.setattr(
        "worker.main.repos.get_ripe_sources",
        AsyncMock(return_value=[telegram_source, site_source]),
    )
    monkeypatch.setattr(
        "worker.main.repos.grouping_is_due",
        AsyncMock(return_value=False),
    )
    notify = AsyncMock(return_value=True)
    monkeypatch.setattr("worker.main.notify_operator", notify)

    await tick_collector(
        {
            "session_factory": session_factory,
            "bot": AsyncMock(),
            "split": split,
        }
    )

    assert split.collect.await_args_list[0].args == (1,)
    assert split.collect.await_args_list[1].args == (2,)
    assert split.collect.await_count == 2
    assert split.cluster.await_count == 0

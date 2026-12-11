from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from db import models as m
from db import repos
from worker.main import tick_collector


@pytest.mark.asyncio
async def test_five_telegram_errors_pause_source_and_notify_operator(
    session_factory,
    monkeypatch,
):
    async with session_factory() as session:
        source_id = await repos.create_source(
            session,
            code="tg_errors",
            display_name="Broken Telegram source",
            kind="telegram",
        )
        await repos.create_telegram_source(
            session,
            source_id=source_id,
            tg_channel_id=987654,
            username="broken_channel",
            title="Broken source",
        )
        await session.commit()

    source = SimpleNamespace(
        id=source_id,
        code="tg_errors",
        kind="telegram",
    )
    split = SimpleNamespace(
        collect=AsyncMock(side_effect=RuntimeError("TG unavailable")),
        cluster=AsyncMock(return_value=0),
    )
    monkeypatch.setattr(
        "worker.main.repos.get_ripe_sources",
        AsyncMock(return_value=[source]),
    )
    monkeypatch.setattr(
        "worker.main.repos.grouping_is_due",
        AsyncMock(return_value=False),
    )
    notify = AsyncMock(return_value=True)
    monkeypatch.setattr("worker.main.notify_operator", notify)
    ctx = {
        "session_factory": session_factory,
        "bot": AsyncMock(),
        "split": split,
    }

    for _ in range(4):
        await tick_collector(ctx)
    async with session_factory() as session:
        before_threshold = await repos.get_telegram_source(
            session,
            source_id,
        )
    assert before_threshold.status == "error"
    assert before_threshold.error_count == 4
    notify.assert_not_awaited()

    await tick_collector(ctx)

    async with session_factory() as session:
        paused = await repos.get_telegram_source(session, source_id)

    assert paused.status == "paused"
    assert paused.error_count == 5
    notify.assert_awaited_once()
    assert "после 5 ошибок" in notify.await_args.args[1]
    assert "tg_errors" in notify.await_args.args[1]

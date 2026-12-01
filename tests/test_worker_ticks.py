import pytest
from unittest.mock import AsyncMock

from db import repos
from db.session import utcnow
from worker.drafts_cleanup import cleanup_drafts
from worker.main import cleanup_ttl, tick_collector


@pytest.mark.asyncio
async def test_tick_collector_isolates_topic_failure(session_factory, monkeypatch):
    split = AsyncMock()

    async def collect(topic_code):
        if topic_code == "russia":
            raise RuntimeError("boom")
        return 1

    async def cluster(topic_code):
        return 0

    split.collect = AsyncMock(side_effect=collect)
    split.cluster = AsyncMock(side_effect=cluster)

    monkeypatch.setattr(repos, "get_ripe_topics", AsyncMock(return_value=["russia", "world"]))
    monkeypatch.setattr(repos, "update_topic_last_collected", AsyncMock(return_value=None))
    monkeypatch.setattr(
        repos,
        "has_active_topic_channels",
        AsyncMock(return_value=True),
    )

    ctx = {"session_factory": session_factory, "split": split}
    await tick_collector(ctx)  # must not raise

    assert split.collect.await_count == 2
    assert split.cluster.await_count == 1


@pytest.mark.asyncio
async def test_tick_collector_groups_during_sleep_when_due(
    session_factory, monkeypatch
):
    split = AsyncMock()
    split.collect = AsyncMock(return_value=1)
    split.cluster = AsyncMock(return_value=0)

    monkeypatch.setattr(repos, "get_ripe_topics", AsyncMock(return_value=["russia"]))
    monkeypatch.setattr(repos, "update_topic_last_collected", AsyncMock(return_value=None))
    monkeypatch.setattr(
        repos,
        "has_active_topic_channels",
        AsyncMock(return_value=False),
    )
    monkeypatch.setattr(
        repos,
        "get_topic_last_grouped",
        AsyncMock(return_value=None),
    )

    ctx = {"session_factory": session_factory, "split": split}
    await tick_collector(ctx)

    assert split.collect.await_count == 1
    assert split.cluster.await_count == 1


@pytest.mark.asyncio
async def test_tick_collector_throttles_grouping_during_sleep(
    session_factory, monkeypatch
):
    split = AsyncMock()
    split.collect = AsyncMock(return_value=1)
    split.cluster = AsyncMock(return_value=0)

    monkeypatch.setattr(repos, "get_ripe_topics", AsyncMock(return_value=["russia"]))
    monkeypatch.setattr(repos, "update_topic_last_collected", AsyncMock(return_value=None))
    monkeypatch.setattr(
        repos,
        "has_active_topic_channels",
        AsyncMock(return_value=False),
    )
    monkeypatch.setattr(
        repos,
        "get_topic_last_grouped",
        AsyncMock(return_value=utcnow()),
    )

    ctx = {"session_factory": session_factory, "split": split}
    await tick_collector(ctx)

    assert split.collect.await_count == 1
    assert split.cluster.await_count == 0


@pytest.mark.asyncio
async def test_tick_generator_isolates_channel_failure(session_factory, monkeypatch):
    monkeypatch.setattr(
        repos,
        "get_channels_due_for_generation",
        AsyncMock(
            return_value=[
                {"channel_id": 1, "generate_interval_sec": 900, "drafts_limit": 10, "mode": "manual"},
                {"channel_id": 2, "generate_interval_sec": 900, "drafts_limit": 10, "mode": "manual"},
            ]
        ),
    )

    import worker.generation as gen

    calls = []

    async def fake_generate(ctx, info):
        calls.append(info["channel_id"])
        if info["channel_id"] == 1:
            raise RuntimeError("boom")

    monkeypatch.setattr(gen, "generate_for_channel", fake_generate)

    ctx = {
        "session_factory": session_factory,
        "bot": AsyncMock(),
        "llm": AsyncMock(),
        "redis": AsyncMock(),
    }
    await gen.tick_generator(ctx)  # must not raise

    assert calls == [1, 2]


@pytest.mark.asyncio
async def test_cleanup_ttl_runs_on_empty_db(session_factory):
    ctx = {"session_factory": session_factory}
    await cleanup_ttl(ctx)  # must not raise on empty database


@pytest.mark.asyncio
async def test_cleanup_drafts_runs_on_empty_db(session_factory):
    ctx = {"session_factory": session_factory, "bot": None}
    await cleanup_drafts(ctx)  # must not raise on empty database

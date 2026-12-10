import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlparse

import pytest
from sqlalchemy.engine import make_url

from bot import polling_lock as polling_lock_module
from bot.polling_lock import PollingLockError, polling_lock
from config import settings
from runtime_guard import RuntimeIdentityError, verify_runtime_identity


class FakeBot:
    def __init__(self, username: str) -> None:
        self.username = username

    async def get_me(self):
        return SimpleNamespace(username=self.username)


def _redis_db() -> int:
    path = urlparse(settings.redis_url).path or "/0"
    return int(path.lstrip("/") or 0)


@pytest.mark.asyncio
async def test_runtime_identity_accepts_expected_values(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "test")
    monkeypatch.setattr(settings, "expected_bot_username", "@expected_bot")
    monkeypatch.setattr(
        settings,
        "expected_mysql_database",
        make_url(settings.mysql_dsn).database,
    )
    monkeypatch.setattr(settings, "expected_redis_db", _redis_db())

    identity = await verify_runtime_identity(FakeBot("expected_bot"))

    assert identity["bot"] == "@expected_bot"
    assert identity["mysql_database"] == make_url(settings.mysql_dsn).database
    assert identity["redis_db"] == _redis_db()


@pytest.mark.asyncio
async def test_runtime_identity_rejects_wrong_bot(monkeypatch):
    monkeypatch.setattr(settings, "expected_bot_username", "expected_bot")

    with pytest.raises(RuntimeIdentityError, match="BOT_TOKEN"):
        await verify_runtime_identity(FakeBot("another_bot"))


@pytest.mark.asyncio
async def test_runtime_identity_rejects_wrong_database(monkeypatch):
    monkeypatch.setattr(settings, "expected_bot_username", "")
    monkeypatch.setattr(settings, "expected_mysql_database", "wrong_database")

    with pytest.raises(RuntimeIdentityError, match="MySQL"):
        await verify_runtime_identity(FakeBot("expected_bot"))


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.closed = 0

    async def set(self, key, value, nx=False, ex=None):
        if nx and key in self.values:
            return None
        self.values[key] = value
        return True

    async def eval(self, script, numkeys, key, *args):
        if len(args) == 1:
            if self.values.get(key) == args[0]:
                self.values.pop(key, None)
                return 1
            return 0
        return 1 if self.values.get(key) == args[0] else 0

    async def aclose(self):
        self.closed += 1


class FakeRedisFactory:
    shared = FakeRedis()

    @classmethod
    def from_url(cls, url, **kwargs):
        return cls.shared


@pytest.mark.asyncio
async def test_polling_lock_blocks_second_instance_and_releases(monkeypatch):
    fake = FakeRedis()
    FakeRedisFactory.shared = fake
    monkeypatch.setattr(polling_lock_module, "Redis", FakeRedisFactory)

    async with polling_lock():
        assert fake.values
        with pytest.raises(PollingLockError):
            async with polling_lock():
                pass

    assert not fake.values


@pytest.mark.asyncio
async def test_polling_lock_reports_lock_loss(monkeypatch):
    fake = FakeRedis()
    FakeRedisFactory.shared = fake
    monkeypatch.setattr(polling_lock_module, "Redis", FakeRedisFactory)
    monkeypatch.setattr(
        polling_lock_module,
        "POLLING_LOCK_RENEW_SEC",
        0.01,
    )

    async with polling_lock() as handle:
        fake.values.clear()
        await asyncio.wait_for(handle.lost.wait(), timeout=1)

    assert handle.reason is not None
    assert "потерян" in handle.reason


class RenewErrorRedis(FakeRedis):
    def __init__(self) -> None:
        super().__init__()
        self.renew_errors = 0

    async def eval(self, script, numkeys, key, *args):
        if len(args) == 2:
            self.renew_errors += 1
            raise RuntimeError("redis is down")
        return await super().eval(script, numkeys, key, *args)


@pytest.mark.asyncio
async def test_polling_lock_stops_after_three_renew_errors(monkeypatch):
    fake = RenewErrorRedis()
    FakeRedisFactory.shared = fake
    monkeypatch.setattr(polling_lock_module, "Redis", FakeRedisFactory)
    monkeypatch.setattr(
        polling_lock_module,
        "POLLING_LOCK_RENEW_SEC",
        0.01,
    )

    async with polling_lock() as handle:
        await asyncio.wait_for(handle.lost.wait(), timeout=1)

    assert fake.renew_errors == 3
    assert handle.reason is not None
    assert "Redis" in handle.reason


@pytest.mark.asyncio
async def test_poll_until_lock_lost_stops_polling_and_exits(monkeypatch):
    from bot import main as bot_main

    class FakeDispatcher:
        def __init__(self) -> None:
            self.stop_event = asyncio.Event()
            self.stopped = False

        async def start_polling(self, bot):
            await self.stop_event.wait()

        async def stop_polling(self):
            self.stopped = True
            self.stop_event.set()

    dispatcher = FakeDispatcher()
    handle = SimpleNamespace(lost=asyncio.Event(), reason="lock lost")
    handle.lost.set()
    notify = AsyncMock()
    monkeypatch.setattr(bot_main, "_notify_lock_loss", notify)

    with pytest.raises(SystemExit) as exc_info:
        await bot_main._poll_until_lock_lost(
            dispatcher,
            AsyncMock(),
            handle,
        )

    assert exc_info.value.code == 1
    assert dispatcher.stopped is True
    notify.assert_awaited_once()

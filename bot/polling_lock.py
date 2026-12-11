import asyncio
import contextlib
import logging
import secrets
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from redis.asyncio import Redis

from config import settings


logger = logging.getLogger(__name__)

POLLING_LOCK_KEY = "lock:bot:polling"
POLLING_LOCK_TTL_SEC = 60
POLLING_LOCK_RENEW_SEC = 20
MAX_RENEW_ERRORS = 3


class PollingLockError(RuntimeError):
    pass


@dataclass
class PollingLockHandle:
    lost: asyncio.Event = field(default_factory=asyncio.Event)
    reason: str | None = None

    def mark_lost(self, reason: str) -> None:
        if not self.lost.is_set():
            self.reason = reason
            self.lost.set()


_RENEW_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('expire', KEYS[1], ARGV[2])
end
return 0
"""

_RELEASE_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""


@asynccontextmanager
async def polling_lock():
    client = Redis.from_url(settings.redis_url, decode_responses=True)
    token = secrets.token_urlsafe(16)
    try:
        acquired = await client.set(
            POLLING_LOCK_KEY,
            token,
            nx=True,
            ex=POLLING_LOCK_TTL_SEC,
        )
    except Exception as exc:
        await client.aclose()
        raise PollingLockError(
            "Не удалось получить Redis-lock для polling"
        ) from exc

    if not acquired:
        await client.aclose()
        raise PollingLockError(
            "Другой экземпляр бота уже выполняет polling"
        )

    handle = PollingLockHandle()

    async def renew() -> None:
        consecutive_errors = 0
        while True:
            await asyncio.sleep(POLLING_LOCK_RENEW_SEC)
            try:
                renewed = await client.eval(
                    _RENEW_SCRIPT,
                    1,
                    POLLING_LOCK_KEY,
                    token,
                    POLLING_LOCK_TTL_SEC,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                consecutive_errors += 1
                logger.exception(
                    "Не удалось продлить polling lock "
                    "(ошибка %s/%s подряд)",
                    consecutive_errors,
                    MAX_RENEW_ERRORS,
                )
                if consecutive_errors >= MAX_RENEW_ERRORS:
                    reason = (
                        "Redis недоступен для продления polling lock "
                        f"{consecutive_errors} раза подряд"
                    )
                    logger.critical(reason)
                    handle.mark_lost(reason)
                    return
                continue

            consecutive_errors = 0
            if not renewed:
                reason = (
                    "Polling lock потерян: возможно, запущен второй бот"
                )
                logger.critical(reason)
                handle.mark_lost(reason)
                return

    renew_task = asyncio.create_task(renew())
    try:
        yield handle
    finally:
        renew_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await renew_task
        try:
            await client.eval(
                _RELEASE_SCRIPT,
                1,
                POLLING_LOCK_KEY,
                token,
            )
        except Exception:
            logger.exception("Не удалось освободить polling lock")
        await client.aclose()


__all__ = [
    "MAX_RENEW_ERRORS",
    "POLLING_LOCK_KEY",
    "PollingLockHandle",
    "PollingLockError",
    "polling_lock",
]

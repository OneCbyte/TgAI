import asyncio
import contextlib
import logging
import secrets
from contextlib import asynccontextmanager


logger = logging.getLogger(__name__)

_RELEASE_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""

_RENEW_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('expire', KEYS[1], ARGV[2])
end
return 0
"""


async def _release(redis, key: str, token: str) -> None:
    try:
        await redis.eval(_RELEASE_SCRIPT, 1, key, token)
    except Exception:
        logger.exception("Не удалось освободить Redis-lock %s", key)


@asynccontextmanager
async def redis_lock(redis, key: str, ttl_sec: int):
    """Yield True when the lock is acquired; always release only our token."""
    if redis is None:
        yield True
        return

    token = secrets.token_urlsafe(16)
    acquired = await redis.set(key, token, nx=True, ex=ttl_sec)
    if not acquired:
        yield False
        return

    renew_interval = max(1, ttl_sec // 3)

    async def renew() -> None:
        while True:
            await asyncio.sleep(renew_interval)
            try:
                renewed = await redis.eval(
                    _RENEW_SCRIPT,
                    1,
                    key,
                    token,
                    ttl_sec,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Не удалось продлить Redis-lock %s", key)
                continue
            if not renewed:
                logger.error("Redis-lock %s потерян", key)
                return

    renew_task = asyncio.create_task(renew())
    try:
        yield True
    finally:
        renew_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await renew_task
        await _release(redis, key, token)


__all__ = ["redis_lock"]

from urllib.parse import urlparse

from arq import create_pool
from arq.connections import RedisSettings

from config import settings
from db.session import make_engine, make_session_factory


engine = make_engine()
session_factory = make_session_factory(engine)

_arq_pool = None


def build_redis_settings() -> RedisSettings:
    url = urlparse(settings.redis_url)
    return RedisSettings(
        host=url.hostname or "localhost",
        port=url.port or 6379,
        database=int((url.path or "/0").lstrip("/") or 0),
    )


async def get_arq():
    global _arq_pool
    if _arq_pool is None:
        _arq_pool = await create_pool(build_redis_settings())
    return _arq_pool

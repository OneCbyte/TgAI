from arq import create_pool

from config import settings
from db.session import make_engine, make_session_factory
from redis_config import build_redis_settings


engine = make_engine()
session_factory = make_session_factory(engine)

_arq_pool = None


def build_redis_settings_for_arq():
    return build_redis_settings(settings.redis_url)


async def get_arq():
    global _arq_pool
    if _arq_pool is None:
        _arq_pool = await create_pool(build_redis_settings_for_arq())
    return _arq_pool

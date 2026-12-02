import logging
from urllib.parse import urlparse

from sqlalchemy.engine import make_url

from config import settings


logger = logging.getLogger(__name__)


class RuntimeIdentityError(RuntimeError):
    pass


def _redis_database() -> int:
    parsed = urlparse(settings.redis_url)
    raw_database = (parsed.path or "/0").lstrip("/").split("/", 1)[0]
    return int(raw_database) if raw_database else 0


async def verify_runtime_identity(bot) -> dict[str, str | int]:
    """Fail fast when a process is pointed at the wrong bot or database."""
    me = await bot.get_me()
    actual_username = (me.username or "").lstrip("@").lower()
    expected_username = settings.expected_bot_username.strip().lstrip("@").lower()
    if expected_username and actual_username != expected_username:
        raise RuntimeIdentityError(
            "Неверный BOT_TOKEN: "
            f"ожидался @{expected_username}, получен @{actual_username}"
        )

    database_name = make_url(settings.mysql_dsn).database or ""
    expected_database = settings.expected_mysql_database.strip()
    if expected_database and database_name != expected_database:
        raise RuntimeIdentityError(
            "Неверная MySQL-база: "
            f"ожидалась {expected_database}, получена {database_name}"
        )

    redis_db = _redis_database()
    if (
        settings.expected_redis_db is not None
        and redis_db != settings.expected_redis_db
    ):
        raise RuntimeIdentityError(
            "Неверная Redis DB: "
            f"ожидалась {settings.expected_redis_db}, получена {redis_db}"
        )

    identity = {
        "app_env": settings.app_env,
        "bot": f"@{actual_username}" if actual_username else "unknown",
        "mysql_database": database_name,
        "redis_db": redis_db,
    }
    logger.info(
        "Runtime identity: env=%s bot=%s db=%s redis_db=%s",
        identity["app_env"],
        identity["bot"],
        identity["mysql_database"],
        identity["redis_db"],
    )
    return identity


__all__ = ["RuntimeIdentityError", "verify_runtime_identity"]

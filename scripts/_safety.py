from sqlalchemy.engine import make_url

from config import settings


def require_test_database() -> None:
    database_name = make_url(settings.mysql_dsn).database or ""
    if not database_name.endswith("_test"):
        raise SystemExit(
            "REFUSE: скрипт можно запускать только на тестовой БД "
            f"(получена {database_name!r})"
        )


__all__ = ["require_test_database"]

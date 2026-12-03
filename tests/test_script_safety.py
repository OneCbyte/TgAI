import pytest

from config import settings
from scripts._safety import require_test_database


def test_require_test_database_accepts_test_db(monkeypatch):
    monkeypatch.setattr(
        settings,
        "mysql_dsn",
        "mysql+aiomysql://tgai:tgai@localhost:3306/tgai_test",
    )
    require_test_database()


def test_require_test_database_rejects_prod_db(monkeypatch):
    monkeypatch.setattr(
        settings,
        "mysql_dsn",
        "mysql+aiomysql://tgai:tgai@localhost:3306/tgai",
    )
    with pytest.raises(SystemExit, match="REFUSE"):
        require_test_database()

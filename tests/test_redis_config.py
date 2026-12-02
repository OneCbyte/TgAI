import ssl

from config import settings
from db.session import _mysql_connect_args
from redis_config import build_redis_settings, redis_database


def test_redis_settings_parse_tls_and_auth():
    settings_obj = build_redis_settings(
        "rediss://user:p%40ss@redis.example:6380/2"
    )

    assert settings_obj.host == "redis.example"
    assert settings_obj.port == 6380
    assert settings_obj.database == 2
    assert settings_obj.username == "user"
    assert settings_obj.password == "p@ss"
    assert settings_obj.ssl is True
    assert settings_obj.ssl_check_hostname is True


def test_redis_settings_parse_plain_url():
    settings_obj = build_redis_settings("redis://localhost:6379/1")

    assert settings_obj.database == 1
    assert settings_obj.password is None
    assert settings_obj.ssl is False
    assert redis_database("redis://localhost:6379/3") == 3


def test_mysql_ssl_connect_args(monkeypatch):
    monkeypatch.setattr(settings, "mysql_ssl", True)
    monkeypatch.setattr(settings, "mysql_ssl_ca", "")
    monkeypatch.setattr(settings, "mysql_ssl_verify_cert", True)
    monkeypatch.setattr(settings, "mysql_ssl_verify_identity", True)

    args = _mysql_connect_args()

    context = args["ssl"]
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


def test_mysql_without_ssl(monkeypatch):
    monkeypatch.setattr(settings, "mysql_ssl", False)
    assert _mysql_connect_args() == {}

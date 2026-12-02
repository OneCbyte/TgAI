from urllib.parse import parse_qs, unquote, urlparse

from arq.connections import RedisSettings


def redis_database(url: str) -> int:
    path = urlparse(url).path or "/0"
    raw = path.lstrip("/").split("/", 1)[0]
    return int(raw) if raw else 0


def build_redis_settings(url: str) -> RedisSettings:
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    ssl_enabled = parsed.scheme in {"rediss", "rediss+sentinel"} or (
        query.get("ssl", ["false"])[0].lower() in {"1", "true", "yes"}
    )

    return RedisSettings(
        host=parsed.hostname or "localhost",
        port=parsed.port or 6379,
        database=redis_database(url),
        username=unquote(parsed.username) if parsed.username else None,
        password=unquote(parsed.password) if parsed.password else None,
        ssl=ssl_enabled,
        ssl_cert_reqs=query.get("ssl_cert_reqs", ["required"])[0],
        ssl_ca_certs=query.get("ssl_ca_certs", [None])[0],
        ssl_check_hostname=query.get(
            "ssl_check_hostname",
            ["true"],
        )[0].lower()
        in {"1", "true", "yes"},
    )


__all__ = ["build_redis_settings", "redis_database"]

import ssl
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from config import settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _mysql_connect_args() -> dict:
    if not settings.mysql_ssl:
        return {}
    context = ssl.create_default_context(
        cafile=settings.mysql_ssl_ca or None,
    )
    context.check_hostname = settings.mysql_ssl_verify_identity
    if settings.mysql_ssl_verify_cert:
        context.verify_mode = ssl.CERT_REQUIRED
    else:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return {"ssl": context}


def make_engine(echo: bool = False) -> AsyncEngine:
    return create_async_engine(
        settings.mysql_dsn,
        pool_pre_ping=True,
        pool_recycle=3600,
        echo=echo,
        connect_args=_mysql_connect_args(),
    )


def make_session_factory(
    engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

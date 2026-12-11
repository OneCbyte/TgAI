from __future__ import annotations

import asyncio
import inspect
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from contracts.news import NewsItem
from db.session import utcnow


logger = logging.getLogger(__name__)

DEFAULT_LIMIT = 100
MAX_FLOOD_RETRIES = 2
DEFAULT_FLOOD_BACKOFF_SEC = 5.0
RECONNECT_BACKOFF_SEC = 1.0

# MVP-эвристика. Список намеренно короткий, чтобы не отбрасывать обычные посты.
PROMO_WORDS = (
    "подпис",
    "реклам",
    "промокод",
    "скидк",
    "заработ",
    "казино",
    "ставк",
    "перейти",
    "жми",
)
LINK_RE = re.compile(r"https?://|t\.me/", re.IGNORECASE)


class TelegramSessionError(RuntimeError):
    """The Telethon session is missing or not authorized."""


class TelegramChannelError(RuntimeError):
    """The Telegram channel cannot be read or is not a public broadcast."""


class _TelegramFloodGate:
    """Account-wide pause for all Telegram requests after FloodWait."""

    def __init__(self) -> None:
        self._blocked_until = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        while True:
            async with self._lock:
                delay = self._blocked_until - time.monotonic()
            if delay <= 0:
                return
            logger.warning(
                "Telegram FloodWait: пауза всех TG-запросов %.1f сек",
                delay,
            )
            await asyncio.sleep(delay)

    async def block(self, seconds: Any) -> float:
        try:
            value = max(0.0, float(seconds))
        except (TypeError, ValueError):
            value = DEFAULT_FLOOD_BACKOFF_SEC
        async with self._lock:
            until = time.monotonic() + value
            if until > self._blocked_until:
                self._blocked_until = until
        logger.warning(
            "Telegram FloodWait: блокирую все TG-запросы на %.1f сек",
            value,
        )
        return value


_FLOOD_GATE = _TelegramFloodGate()


@dataclass(frozen=True)
class TelegramChannelPreview:
    tg_channel_id: int
    username: str | None
    title: str | None
    items: list[NewsItem]


class TelegramParser:
    """Adapter for public Telegram broadcast channels.

    The transport is injectable: tests pass a fake ``client`` with an
    ``iter_messages`` async iterator, while production creates a Telethon
    client lazily from settings. No join/import-chat calls are made.
    """

    def __init__(
        self,
        *,
        source_code: str,
        channel_id: int | str,
        username: str | None = None,
        channel_title: str | None = None,
        include_forwards: bool = False,
        limit: int = DEFAULT_LIMIT,
        last_message_id: int | None = None,
        client: Any | None = None,
        client_factory: Callable[[], Any] | None = None,
        api_id: int | None = None,
        api_hash: str | None = None,
        session_path: str | None = None,
        proxy: Any | None = None,
    ) -> None:
        if not source_code:
            raise ValueError("source_code is required")
        if channel_id is None or str(channel_id).strip() == "":
            raise ValueError("channel_id is required")

        self.source_code = source_code
        self.channel_id = channel_id
        self.username = username.lstrip("@").strip() if username else None
        self.channel_title = channel_title
        self.include_forwards = include_forwards
        self.limit = max(1, int(limit))
        self._cursor = last_message_id
        self._client = client
        self._client_factory = client_factory
        self._owns_client = False
        self._api_id = api_id
        self._api_hash = api_hash
        self._session_path = session_path
        self._proxy = proxy

        channel_value = str(channel_id)
        self.channel = (
            int(channel_value)
            if channel_value.lstrip("-").isdigit()
            else channel_id
        )

    @classmethod
    def from_source(
        cls,
        source_code: str,
        config: dict | None = None,
        **kwargs: Any,
    ) -> "TelegramParser":
        cfg = dict(config or {})
        channel_id = cfg.get("channel_id")
        if channel_id is None:
            channel_id = cfg.get("tg_channel_id")
        if channel_id is None and source_code.startswith("tg_"):
            channel_id = source_code[3:]
        if channel_id is None:
            raise ValueError(
                f"Telegram source {source_code} has no channel_id in config"
            )

        return cls(
            source_code=source_code,
            channel_id=channel_id,
            username=cfg.get("username"),
            channel_title=cfg.get("channel_title") or cfg.get("title"),
            include_forwards=bool(cfg.get("include_forwards", False)),
            limit=int(cfg.get("limit") or DEFAULT_LIMIT),
            last_message_id=cfg.get("last_message_id"),
            api_id=cfg.get("api_id"),
            api_hash=cfg.get("api_hash"),
            session_path=cfg.get("session_path"),
            proxy=cfg.get("proxy"),
            **kwargs,
        )

    async def fetch_after(
        self,
        last_message_id: int | None = None,
        *,
        limit: int | None = None,
    ) -> tuple[list[NewsItem], int | None]:
        """Return new items and the updated incremental cursor.

        If ``last_message_id`` is set, only messages with larger ids are
        requested. The first call without a cursor fetches the latest batch.
        """

        client = await self._get_client()
        messages = await self._collect_messages(
            client,
            last_message_id,
            max(1, int(limit or self.limit)),
        )
        items = self._map_messages(messages)
        cursor = self._next_cursor(messages, last_message_id)
        self._cursor = cursor
        return items, cursor

    async def get_news(
        self,
        topic_code: str | None = None,
        rubric_code: str = "0",
        size: int | None = None,
        query: str = "",
    ) -> list[NewsItem]:
        """NewsParser-compatible entry point.

        Telegram has no rubrics, so ``topic_code`` and ``rubric_code`` are
        ignored. The cursor is kept on the adapter instance; the global-pool
        stage will persist it in ``telegram_sources.last_message_id``.
        """

        items, _ = await self.fetch_after(
            self._cursor,
            limit=size or self.limit,
        )
        return items

    async def preview_channel(
        self,
        *,
        limit: int = 10,
    ) -> TelegramChannelPreview:
        """Read a public broadcast channel without writing anything."""

        client = await self._get_client()
        entity = await self._get_entity(client)
        if not bool(getattr(entity, "broadcast", False)):
            raise TelegramChannelError(
                "Это не публичный broadcast-канал: добавление источника "
                "поддерживается только для каналов."
            )
        messages = await self._collect_messages(
            client,
            None,
            max(1, int(limit)),
            entity=entity,
        )
        return TelegramChannelPreview(
            tg_channel_id=int(getattr(entity, "id", self.channel)),
            username=getattr(entity, "username", None),
            title=getattr(entity, "title", None),
            items=self._map_messages(messages),
        )

    async def close(self) -> None:
        if self._owns_client and self._client is not None:
            disconnect = getattr(self._client, "disconnect", None)
            if callable(disconnect):
                result = disconnect()
                if inspect.isawaitable(result):
                    await result

    async def _get_entity(self, client: Any) -> Any:
        for attempt in range(MAX_FLOOD_RETRIES + 1):
            await _FLOOD_GATE.wait()
            try:
                return await client.get_entity(self.channel)
            except Exception as exc:
                if _is_flood_wait(exc):
                    await _FLOOD_GATE.block(_flood_delay(exc))
                    if attempt < MAX_FLOOD_RETRIES:
                        continue
                    raise TelegramChannelError(
                        "Telegram временно ограничил запросы; попробуйте позже."
                    ) from exc
                raise TelegramChannelError(
                    f"Не удалось прочитать Telegram-канал: {exc}"
                ) from exc
        raise TelegramChannelError("Не удалось прочитать Telegram-канал.")

    async def _get_client(self) -> Any:
        if self._client is None:
            self._build_client()
        if self._client is None:
            raise RuntimeError("Telegram client is not configured")

        client = self._client
        if self._owns_client:
            is_connected = getattr(client, "is_connected", None)
            if callable(is_connected) and not is_connected():
                result = client.connect()
                if inspect.isawaitable(result):
                    await result

            is_authorized = getattr(client, "is_user_authorized", None)
            if callable(is_authorized):
                authorized = is_authorized()
                if inspect.isawaitable(authorized):
                    authorized = await authorized
                if not authorized:
                    raise TelegramSessionError(
                        "Telegram-сессия не авторизована. "
                        "Перезапустите авторизацию Telethon."
                    )
        return client

    def _build_client(self) -> None:
        if self._client_factory is not None:
            self._client = self._client_factory()
            return

        from telethon import TelegramClient

        api_id = self._api_id
        if api_id is None:
            api_id = _setting("telegram_api_id", None)
        api_hash = self._api_hash or _setting("telegram_api_hash", "")
        if not api_id or not api_hash:
            raise RuntimeError(
                "Telegram API credentials are not configured "
                "(telegram_api_id/telegram_api_hash)"
            )

        session_path = (
            self._session_path
            or _setting(
                "telegram_session_path",
                "session_data/parser_session",
            )
        )
        path = Path(session_path)
        parent = path.parent if path.parent != Path("") else Path(".")
        parent.mkdir(parents=True, exist_ok=True)
        session_file = (
            path if path.suffix == ".session" else Path(f"{path}.session")
        )
        if not session_file.is_file() or session_file.stat().st_size == 0:
            raise TelegramSessionError(
                f"Session-файл Telegram не найден: {session_file}. "
                "Положите авторизованную session в session_data/ или "
                "перезапустите авторизацию."
            )

        proxy = self._proxy
        if proxy is None:
            proxy = _setting("telegram_proxy", "")

        self._client = TelegramClient(
            str(path),
            int(api_id),
            str(api_hash),
            proxy=_normalize_proxy(proxy),
        )
        self._owns_client = True

    async def _collect_messages(
        self,
        client: Any,
        last_message_id: int | None,
        limit: int,
        *,
        entity: Any | None = None,
    ) -> list[Any]:
        for attempt in range(MAX_FLOOD_RETRIES + 1):
            await _FLOOD_GATE.wait()
            try:
                messages: list[Any] = []
                kwargs: dict[str, Any] = {"limit": limit}
                if last_message_id is not None:
                    kwargs["min_id"] = last_message_id
                    kwargs["reverse"] = True
                async for message in client.iter_messages(
                    entity or self.channel,
                    **kwargs,
                ):
                    messages.append(message)
                return messages
            except Exception as exc:
                if _is_flood_wait(exc):
                    await _FLOOD_GATE.block(_flood_delay(exc))
                    if attempt < MAX_FLOOD_RETRIES:
                        continue
                    raise TelegramChannelError(
                        "Telegram временно ограничил запросы; попробуйте позже."
                    ) from exc
                if (
                    isinstance(exc, (ConnectionError, OSError))
                    and attempt < 1
                ):
                    await asyncio.sleep(RECONNECT_BACKOFF_SEC)
                    continue
                raise
        return []

    def _map_messages(self, messages: list[Any]) -> list[NewsItem]:
        ordered = sorted(
            messages,
            key=lambda message: int(getattr(message, "id", 0) or 0),
        )
        seen_albums: set[Any] = set()
        items: list[NewsItem] = []

        for message in ordered:
            album_id = getattr(message, "grouped_id", None)
            if album_id is not None:
                if album_id in seen_albums:
                    continue
                seen_albums.add(album_id)
                # MVP: the first message of an album owns its text/caption.
                album_messages = [
                    candidate
                    for candidate in ordered
                    if getattr(candidate, "grouped_id", None) == album_id
                ]
                primary = album_messages[0]
            else:
                primary = message

            if _is_service_message(primary):
                continue
            text = _message_text(primary)
            if not text:
                continue
            if _is_forward(primary) and not self.include_forwards:
                continue
            if _is_ad(text):
                continue

            item = self._to_news_item(primary)
            if item is not None:
                items.append(item)

        return items

    def _to_news_item(self, message: Any) -> NewsItem | None:
        message_id = getattr(message, "id", None)
        if message_id is None:
            return None
        text = _message_text(message)
        if not text:
            return None

        body = text.strip()
        title = _first_non_empty_line(body)
        if not title:
            return None

        username = self.username
        url = (
            f"https://t.me/{username}/{message_id}"
            if username
            else None
        )
        is_forward = _is_forward(message)
        published_at = _to_utc(getattr(message, "date", None))

        return NewsItem(
            source_code=self.source_code,
            external_id=f"{self.channel_id}:{message_id}",
            topic_code=None,
            url=url,
            title=title[:120],
            snippet=body[:300],
            body=body,
            published_at=published_at,
            fetched_at=utcnow(),
            extra_data={
                "username": username,
                "channel_title": self.channel_title,
                "views": getattr(message, "views", None),
                "forwards": getattr(message, "forwards", None),
                "grouped_id": getattr(message, "grouped_id", None),
                "is_forward": is_forward,
            },
        )

    @staticmethod
    def _next_cursor(
        messages: list[Any],
        last_message_id: int | None,
    ) -> int | None:
        ids = [
            int(getattr(message, "id", 0) or 0)
            for message in messages
            if getattr(message, "id", None) is not None
        ]
        return max(ids) if ids else last_message_id


def build_telegram_parser(
    source_code: str,
    config: dict | None = None,
) -> TelegramParser:
    return TelegramParser.from_source(source_code, config)


def build_telegram_preview_parser(
    username: str,
    *,
    client: Any | None = None,
) -> TelegramParser:
    normalized = username.lstrip("@").strip()
    return TelegramParser(
        source_code=f"preview_{normalized}",
        channel_id=normalized,
        username=normalized,
        client=client,
        limit=10,
    )


def _message_text(message: Any) -> str:
    for attribute in ("text", "message", "caption"):
        value = getattr(message, attribute, None)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def _first_non_empty_line(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def _is_service_message(message: Any) -> bool:
    if getattr(message, "action", None) is not None:
        return True
    return message.__class__.__name__ == "MessageService"


def _is_forward(message: Any) -> bool:
    if getattr(message, "fwd_from", None) is not None:
        return True
    if getattr(message, "forward", None):
        return True
    return bool(getattr(message, "is_forward", False))


def _is_ad(text: str) -> bool:
    """MVP ad heuristic: short text, multiple links and promo words."""

    lowered = text.lower()
    if not any(word in lowered for word in PROMO_WORDS):
        return False
    links = len(LINK_RE.findall(text))
    return len(text) < 220 and links >= 2


def _to_utc(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _setting(name: str, default: Any) -> Any:
    try:
        from config import settings
    except Exception:
        return default
    return getattr(settings, name, default)


def _normalize_proxy(value: Any) -> Any:
    if not value:
        return None
    if isinstance(value, (dict, tuple)):
        return value
    parsed = urlparse(str(value))
    if not parsed.hostname:
        return None
    proxy_type = (
        "socks5"
        if parsed.scheme.lower().startswith("socks5")
        else "http"
    )
    return {
        "proxy_type": proxy_type,
        "addr": parsed.hostname,
        "port": parsed.port or (1080 if proxy_type == "socks5" else 8080),
        "username": parsed.username,
        "password": parsed.password,
        "rdns": True,
    }


def _is_flood_wait(exc: Exception) -> bool:
    return exc.__class__.__name__ == "FloodWaitError"


def _flood_delay(exc: Exception) -> float:
    seconds = getattr(exc, "seconds", DEFAULT_FLOOD_BACKOFF_SEC)
    try:
        value = float(seconds)
    except (TypeError, ValueError):
        value = DEFAULT_FLOOD_BACKOFF_SEC
    return max(value, 0.0)


__all__ = [
    "TelegramParser",
    "TelegramChannelError",
    "TelegramChannelPreview",
    "TelegramSessionError",
    "build_telegram_parser",
    "build_telegram_preview_parser",
]

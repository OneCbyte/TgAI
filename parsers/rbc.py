import asyncio
import hashlib
import html
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

import aiohttp
from bs4 import BeautifulSoup

from contracts.news import NewsItem, NewsSource
from db.session import utcnow


logger = logging.getLogger(__name__)

BASE_URL = "https://www.rbc.ru/search/ajax/"
PAGE_SIZE = 20
DEFAULT_MAX_PAGES = 5
DATE_WINDOW_DAYS = 3
REQUEST_TIMEOUT_SEC = 15
MAX_ATTEMPTS = 3
RETRY_BACKOFF_SEC = (1, 3, 5)
MAX_ARTICLE_FETCHES = 10
ARTICLE_FETCH_CONCURRENCY = 5
MAX_BODY_CHARS = 8000
MAX_SNIPPET_CHARS = 1000
MAX_TITLE_CHARS = 500
FEED_CACHE_TTL_SEC = 120.0
ARTICLE_CACHE_TTL_SEC = 3600.0
ARTICLE_CACHE_MAX_ENTRIES = 256
MOSCOW_TZ = ZoneInfo("Europe/Moscow")
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

ALLOWED_TYPES = frozenset({"article", "short_news"})
NOISE_PREFIXES = (
    "фото:",
    "фото ",
    "оставайтесь на связи",
    "читайте также",
    "смотрите также",
    "материалы по теме",
    "реклама",
    "подписывайтесь",
    "читайте нас",
)


# Rubric code -> RBC categories. ``all`` is handled separately.
RUBRIC_CATEGORIES: dict[str, frozenset[str]] = {
    "politics": frozenset({"Политика"}),
    "society": frozenset({"Общество", "Радио"}),
    "economics": frozenset(
        {
            "Финансы",
            "Бизнес",
            "Инвестиции",
            "Экономика",
            "Недвижимость",
            "Свое дело",
        }
    ),
    "tech": frozenset({"Технологии и медиа"}),
    "sport": frozenset({"Спорт"}),
    "culture": frozenset({"Культура"}),
    "science": frozenset({"Наука"}),
    "world": frozenset({"Мир"}),
}


def clean_text(value: str | None) -> str:
    if not value:
        return ""
    text = html.unescape(str(value))
    text = text.replace("\u00a0", " ").replace("\u200b", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def _one_line(value: str | None) -> str:
    return " ".join(clean_text(value).split())


def _meta_content(soup: BeautifulSoup, key: str) -> str:
    tag = soup.find("meta", attrs={"property": key})
    if tag is None:
        tag = soup.find("meta", attrs={"name": key})
    if tag is None:
        return ""
    return clean_text(tag.get("content"))


def _is_noise(text: str) -> bool:
    lowered = text.lower()
    if lowered.startswith(NOISE_PREFIXES):
        return True
    if "(фото:" in lowered or lowered.startswith("фото:"):
        return True
    return not text


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _item_datetime(item: dict) -> datetime | None:
    parsed = _parse_datetime(item.get("publish_date"))
    if parsed is not None:
        return parsed
    timestamp = item.get("publish_date_t")
    if timestamp is None:
        return None
    try:
        return datetime.fromtimestamp(
            int(timestamp),
            tz=timezone.utc,
        ).replace(tzinfo=None)
    except (TypeError, ValueError, OSError):
        return None


def _item_timestamp(item: dict) -> float:
    timestamp = item.get("publish_date_t")
    if timestamp is not None:
        try:
            return float(timestamp)
        except (TypeError, ValueError):
            pass
    parsed = _item_datetime(item)
    if parsed is None:
        return 0.0
    return parsed.replace(tzinfo=timezone.utc).timestamp()


def _is_paywalled(item: dict) -> bool:
    if item.get("is_paywall"):
        return True
    pay_option = item.get("pay_option")
    return bool(pay_option) and str(pay_option).lower() != "free"


def _is_valid_url(value: str | None) -> bool:
    if not value:
        return False
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()
    return parsed.scheme in {"http", "https"} and (
        host == "rbc.ru" or host.endswith(".rbc.ru")
    )


def _external_id(item: dict) -> str | None:
    value = item.get("id")
    if value:
        return str(value)
    url = item.get("fronturl")
    if not url:
        return None
    return hashlib.sha256(str(url).encode("utf-8")).hexdigest()


def _normalize_image(value: str | None, base_url: str | None) -> str | None:
    if not value:
        return None
    image = urljoin(base_url or "", str(value))
    if image.startswith(("http://", "https://")):
        return image
    return None


def _parse_article_html(page: str, url: str) -> dict:
    soup = BeautifulSoup(page, "html.parser")
    overview = _meta_content(soup, "og:description") or _meta_content(
        soup,
        "description",
    )
    image_url = _normalize_image(_meta_content(soup, "og:image"), url)
    title = _one_line(_meta_content(soup, "og:title"))

    paragraphs: list[str] = []
    for node in soup.find_all("p"):
        text = _one_line(node.get_text(" ", strip=True))
        if _is_noise(text) or text in paragraphs:
            continue
        paragraphs.append(text)

    body = "\n\n".join(paragraphs)
    return {
        "overview": overview,
        "body": body,
        "image_url": image_url,
        "title": title,
    }


class RbcParser:
    """RBC search parser.

    ``rubric_code`` is a local category group (``economics``, ``tech``,
    ``society``, ...). ``all``, empty and ``0`` mean all categories.
    """

    base_url = BASE_URL

    def __init__(
        self,
        *,
        max_pages: int = DEFAULT_MAX_PAGES,
        max_article_fetches: int = MAX_ARTICLE_FETCHES,
        feed_cache_ttl_sec: float = FEED_CACHE_TTL_SEC,
        article_cache_ttl_sec: float = ARTICLE_CACHE_TTL_SEC,
    ) -> None:
        self.max_pages = max(1, int(max_pages))
        self.max_article_fetches = max(0, int(max_article_fetches))
        self.feed_cache_ttl_sec = max(0.0, float(feed_cache_ttl_sec))
        self.article_cache_ttl_sec = max(0.0, float(article_cache_ttl_sec))
        self._feed_items: list[dict] = []
        self._feed_cached_at = 0.0
        self._feed_lock: asyncio.Lock | None = None
        self._article_cache: dict[str, tuple[float, dict]] = {}

    def _lock(self) -> asyncio.Lock:
        if self._feed_lock is None:
            self._feed_lock = asyncio.Lock()
        return self._feed_lock

    async def get_news(
        self,
        topic_code: str,
        rubric_code: str = "0",
        size: int | None = None,
        query: str = "",
    ) -> list[NewsItem]:
        del query
        limit = max(1, int(size or PAGE_SIZE))

        if rubric_code in {"", "0", "all"}:
            categories = None
        else:
            categories = RUBRIC_CATEGORIES.get(rubric_code)
            if categories is None:
                logger.warning("unknown RBC rubric: %s", rubric_code)
                return []

        timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SEC)
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/html;q=0.9",
            "Accept-Language": "ru-RU,ru;q=0.9",
        }

        try:
            async with aiohttp.ClientSession(
                timeout=timeout,
                headers=headers,
            ) as session:
                feed = await self._get_feed(session)
                selected = self._filter_items(feed, categories, limit)
                if not selected:
                    return []
                article_data = await self._enrich(session, selected)
                return [
                    item
                    for item in (
                        self._to_news_item(
                            candidate,
                            article_data.get(candidate.get("fronturl"), {}),
                            topic_code,
                        )
                        for candidate in selected
                    )
                    if item is not None
                ]
        except Exception:
            logger.exception(
                "RBC parsing failed for topic=%s rubric=%s",
                topic_code,
                rubric_code,
            )
            return []

    async def _get_feed(self, session: aiohttp.ClientSession) -> list[dict]:
        now = time.monotonic()
        if (
            self._feed_items
            and self.feed_cache_ttl_sec > 0
            and now - self._feed_cached_at < self.feed_cache_ttl_sec
        ):
            return self._feed_items

        async with self._lock():
            now = time.monotonic()
            if (
                self._feed_items
                and self.feed_cache_ttl_sec > 0
                and now - self._feed_cached_at < self.feed_cache_ttl_sec
            ):
                return self._feed_items
            items = await self._fetch_feed(session)
            if items:
                self._feed_items = items
                self._feed_cached_at = time.monotonic()
            return items

    async def _fetch_feed(self, session: aiohttp.ClientSession) -> list[dict]:
        today = datetime.now(MOSCOW_TZ).date()
        date_from = today - timedelta(days=DATE_WINDOW_DAYS)
        base_params = {
            "project": "rbcnews",
            "dateFrom": date_from.strftime("%d.%m.%Y"),
            "dateTo": today.strftime("%d.%m.%Y"),
            "query": "",
            "material": "",
        }
        cutoff = (utcnow() - timedelta(days=DATE_WINDOW_DAYS)).replace(
            tzinfo=timezone.utc
        ).timestamp()

        items: list[dict] = []
        seen: set[str] = set()
        for page in range(self.max_pages):
            data = await self._fetch_json(
                session,
                {**base_params, "page": str(page)},
            )
            if not data:
                break
            page_items = data.get("items") or []
            if not page_items:
                break

            oldest: float | None = None
            for item in page_items:
                external_id = _external_id(item)
                if external_id is None or external_id in seen:
                    continue
                seen.add(external_id)
                items.append(item)
                timestamp = _item_timestamp(item)
                if timestamp:
                    oldest = (
                        timestamp
                        if oldest is None
                        else min(oldest, timestamp)
                    )

            if not data.get("moreExists"):
                break
            if oldest is not None and oldest < cutoff:
                break

        return items

    async def _fetch_json(
        self,
        session: aiohttp.ClientSession,
        params: dict[str, str],
    ) -> dict | None:
        for attempt in range(MAX_ATTEMPTS):
            try:
                async with session.get(self.base_url, params=params) as response:
                    if response.status == 200:
                        return await response.json(content_type=None)
                    if response.status >= 500:
                        logger.warning(
                            "RBC HTTP %s, attempt %s/%s",
                            response.status,
                            attempt + 1,
                            MAX_ATTEMPTS,
                        )
                    else:
                        logger.warning("RBC HTTP %s", response.status)
                        return None
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                logger.warning(
                    "RBC request failed, attempt %s/%s",
                    attempt + 1,
                    MAX_ATTEMPTS,
                    exc_info=True,
                )
            if attempt < MAX_ATTEMPTS - 1:
                await asyncio.sleep(RETRY_BACKOFF_SEC[attempt])
        return None

    async def _fetch_html(
        self,
        session: aiohttp.ClientSession,
        url: str,
    ) -> str | None:
        for attempt in range(MAX_ATTEMPTS):
            try:
                async with session.get(url) as response:
                    if response.status == 200:
                        return await response.text()
                    if response.status >= 500:
                        logger.warning(
                            "RBC article HTTP %s, attempt %s/%s",
                            response.status,
                            attempt + 1,
                            MAX_ATTEMPTS,
                        )
                    else:
                        logger.warning(
                            "RBC article HTTP %s url=%s",
                            response.status,
                            url,
                        )
                        return None
            except (aiohttp.ClientError, asyncio.TimeoutError):
                logger.warning(
                    "RBC article request failed, attempt %s/%s",
                    attempt + 1,
                    MAX_ATTEMPTS,
                    exc_info=True,
                )
            if attempt < MAX_ATTEMPTS - 1:
                await asyncio.sleep(RETRY_BACKOFF_SEC[attempt])
        return None

    def _filter_items(
        self,
        items: list[dict],
        categories: frozenset[str] | None,
        limit: int,
    ) -> list[dict]:
        cutoff = (utcnow() - timedelta(days=DATE_WINDOW_DAYS)).replace(
            tzinfo=timezone.utc
        ).timestamp()
        selected: dict[str, dict] = {}

        for item in items:
            if item.get("type") not in ALLOWED_TYPES:
                continue
            if _is_paywalled(item):
                continue
            if not _is_valid_url(item.get("fronturl")):
                continue
            if categories is not None:
                category = _one_line(item.get("category"))
                if category not in categories:
                    continue
            timestamp = _item_timestamp(item)
            if timestamp and timestamp < cutoff:
                continue
            external_id = _external_id(item)
            if external_id is None:
                continue
            selected.setdefault(external_id, item)

        result = sorted(
            selected.values(),
            key=_item_timestamp,
            reverse=True,
        )
        return result[:limit]

    async def _enrich(
        self,
        session: aiohttp.ClientSession,
        items: list[dict],
    ) -> dict[str, dict]:
        if self.max_article_fetches <= 0:
            return {}

        targets = items[: self.max_article_fetches]
        result: dict[str, dict] = {}
        semaphore = asyncio.Semaphore(ARTICLE_FETCH_CONCURRENCY)

        async def fetch(item: dict) -> None:
            url = item.get("fronturl")
            if not url:
                return
            cached = self._cached_article(url)
            if cached is not None:
                result[url] = cached
                return
            async with semaphore:
                page = await self._fetch_html(session, url)
            if not page:
                return
            parsed = _parse_article_html(page, url)
            self._store_article(url, parsed)
            result[url] = parsed

        await asyncio.gather(
            *(fetch(item) for item in targets),
            return_exceptions=True,
        )
        return result

    def _cached_article(self, url: str) -> dict | None:
        if self.article_cache_ttl_sec <= 0:
            return None
        cached = self._article_cache.get(url)
        if cached is None:
            return None
        cached_at, data = cached
        if time.monotonic() - cached_at > self.article_cache_ttl_sec:
            self._article_cache.pop(url, None)
            return None
        return data

    def _store_article(self, url: str, data: dict) -> None:
        if self.article_cache_ttl_sec <= 0:
            return
        if len(self._article_cache) >= ARTICLE_CACHE_MAX_ENTRIES:
            oldest_url = min(
                self._article_cache,
                key=lambda key: self._article_cache[key][0],
            )
            self._article_cache.pop(oldest_url, None)
        self._article_cache[url] = (time.monotonic(), data)

    def _to_news_item(
        self,
        item: dict,
        article: dict,
        topic_code: str,
    ) -> NewsItem | None:
        url = item.get("fronturl")
        external_id = _external_id(item)
        if not _is_valid_url(url) or external_id is None:
            return None

        title = _one_line(item.get("title")) or _one_line(article.get("title"))
        if not title:
            return None

        search_body = clean_text(item.get("body"))
        overview = clean_text(article.get("overview")) or search_body
        body = (
            clean_text(article.get("body"))
            or search_body
            or overview
            or title
        )
        if len(body) > MAX_BODY_CHARS:
            body = body[:MAX_BODY_CHARS]

        snippet = overview[:MAX_SNIPPET_CHARS] if overview else body[
            :MAX_SNIPPET_CHARS
        ]
        image_url = article.get("image_url") or _normalize_image(
            item.get("picture"),
            url,
        )
        image_urls = [image_url] if image_url else []

        return NewsItem(
            source_code=NewsSource.RBC,
            external_id=external_id,
            topic_code=topic_code,
            url=url,
            title=title[:MAX_TITLE_CHARS],
            snippet=snippet or None,
            body=body or None,
            image_url=image_url,
            image_urls=image_urls,
            published_at=_item_datetime(item),
            fetched_at=utcnow(),
            extra_data={
                "source_name": "РБК",
                "rbc_category": _one_line(item.get("category")) or None,
                "rbc_type": item.get("type"),
                "rbc_id": item.get("id"),
            },
        )


__all__ = ["RbcParser", "clean_text"]

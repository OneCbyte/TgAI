import asyncio
import html
import logging
import re
from datetime import datetime, timedelta, timezone

import aiohttp

from contracts.news import NewsItem, NewsSource
from db.session import utcnow


logger = logging.getLogger(__name__)

BASE_URL = "https://lenta.ru/search/v2/process"
DEFAULT_PAGE_SIZE = 50
DEFAULT_MAX_PAGES = 3
REQUEST_TIMEOUT_SEC = 15
MAX_ATTEMPTS = 3
RETRY_BACKOFF_SEC = (1, 3, 5)
DATE_WINDOW_DAYS = 3
ARTICLE_BODY_MIN_CHARS = 200
MAX_ARTICLE_FETCHES = 10
ARTICLE_FETCH_CONCURRENCY = 5
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


def clean_body(value: str | None) -> str | None:
    if not value:
        return None
    text = html.unescape(value)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("\u00a0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    cleaned = text.strip()
    return cleaned or None


class LentaParser:
    """Async Lenta.ru search parser.

    Rubric codes are Lenta's `bloc` values. ``0`` (or empty) means "all rubrics"
    and the ``bloc`` parameter is omitted. ``type=1`` keeps only news material.
    """

    base_url = BASE_URL

    def __init__(
        self,
        page_size: int = DEFAULT_PAGE_SIZE,
        max_pages: int = DEFAULT_MAX_PAGES,
    ) -> None:
        self.page_size = page_size
        self.max_pages = max_pages

    def _build_params(
        self,
        rubric_code: str,
        size: int,
        offset: int,
        query: str,
    ) -> dict[str, str]:
        date_to = datetime.now(timezone.utc).date()
        date_from = date_to - timedelta(days=DATE_WINDOW_DAYS)
        params = {
            "from": str(offset),
            "size": str(size),
            "sort": "2",
            "title_only": "0",
            "domain": "1",
            "type": "1",
            "modified,format": "yyyy-MM-dd",
            "modified,from": date_from.isoformat(),
            "modified,to": date_to.isoformat(),
            "query": query,
        }
        if rubric_code and rubric_code != "0":
            params["bloc"] = rubric_code
        return params

    async def _fetch_page(self, session: aiohttp.ClientSession, params: dict[str, str]):
        for attempt in range(MAX_ATTEMPTS):
            try:
                async with session.get(self.base_url, params=params) as response:
                    if response.status == 200:
                        return await response.json(content_type=None)
                    if response.status >= 500:
                        logger.warning(
                            "Lenta HTTP %s, attempt %s/%s",
                            response.status,
                            attempt + 1,
                            MAX_ATTEMPTS,
                        )
                    else:
                        logger.warning("Lenta HTTP %s", response.status)
                        return None
            except (aiohttp.ClientError, asyncio.TimeoutError):
                logger.warning(
                    "Lenta request failed, attempt %s/%s",
                    attempt + 1,
                    MAX_ATTEMPTS,
                    exc_info=True,
                )
            if attempt < MAX_ATTEMPTS - 1:
                await asyncio.sleep(RETRY_BACKOFF_SEC[attempt])
        return None

    def _extract_article_body(self, page: str) -> str | None:
        block_match = re.search(
            r'<div[^>]*class="[^"]*topic-body__content[^"]*"[^>]*>(.*?)</div>',
            page,
            re.DOTALL,
        )
        if block_match is None:
            return None
        paragraphs = re.findall(
            r'<p[^>]*class="[^"]*topic-body__content-text[^"]*"[^>]*>'
            r"(.*?)</p>",
            block_match.group(1),
            re.DOTALL,
        )
        if not paragraphs:
            paragraphs = re.findall(
                r"<p[^>]*>(.*?)</p>",
                block_match.group(1),
                re.DOTALL,
            )
        return clean_body(" ".join(paragraphs))

    async def _fetch_article_body(
        self,
        session: aiohttp.ClientSession,
        url: str,
    ) -> str | None:
        try:
            async with session.get(url) as response:
                if response.status != 200:
                    return None
                page = await response.text()
        except Exception:
            logger.info("Не удалось загрузить статью %s", url, exc_info=True)
            return None
        return self._extract_article_body(page)

    async def _fill_article_bodies(
        self,
        session: aiohttp.ClientSession,
        items: list[NewsItem],
    ) -> None:
        targets = [
            item
            for item in items
            if item.url and len(item.body or "") < ARTICLE_BODY_MIN_CHARS
        ][:MAX_ARTICLE_FETCHES]
        if not targets:
            return
        semaphore = asyncio.Semaphore(ARTICLE_FETCH_CONCURRENCY)

        async def enrich(item: NewsItem) -> None:
            async with semaphore:
                body = await self._fetch_article_body(session, item.url)
            if body:
                item.body = body

        await asyncio.gather(
            *(enrich(item) for item in targets),
            return_exceptions=True,
        )

    async def get_news(
        self,
        topic_code: str,
        rubric_code: str = "0",
        size: int | None = None,
        query: str = "",
    ) -> list[NewsItem]:
        page_size = size or self.page_size
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SEC)
        news_items: list[NewsItem] = []

        try:
            async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
                for page in range(self.max_pages):
                    params = self._build_params(
                        rubric_code,
                        page_size,
                        page * page_size,
                        query,
                    )
                    data = await self._fetch_page(session, params)
                    if not data:
                        break
                    matches = data.get("matches") or []
                    if not matches:
                        break
                    for match in matches:
                        item = self._to_news_item(topic_code, match)
                        if item is not None:
                            news_items.append(item)
                    if len(matches) < page_size:
                        break
                await self._fill_article_bodies(session, news_items)
        except Exception:
            logger.exception("Lenta parsing failed for topic=%s", topic_code)
            return []

        return news_items

    def _to_news_item(self, topic_code: str, match: dict) -> NewsItem | None:
        docid = match.get("docid")
        url = match.get("url")
        if not docid and not url:
            return None

        pubdate = match.get("pubdate")
        published_at = (
            datetime.fromtimestamp(pubdate, tz=timezone.utc).replace(tzinfo=None)
            if pubdate is not None
            else None
        )
        image_urls = (
            match.get("image_urls")
            or match.get("images")
            or match.get("image_url")
        )
        snippet = clean_body(match.get("snippet"))
        if snippet:
            snippet = snippet[:1000]
        return NewsItem(
            source_code=NewsSource.LENTA,
            external_id=str(docid or url),
            topic_code=topic_code,
            url=url,
            title=match.get("title", "Без заголовка"),
            snippet=snippet,
            body=clean_body(match.get("text")) or snippet,
            image_url=match.get("image_url"),
            image_urls=image_urls,
            published_at=published_at,
            fetched_at=utcnow(),
        )


__all__ = ["LentaParser"]

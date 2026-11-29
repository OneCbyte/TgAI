import logging
from datetime import datetime, timedelta

import aiohttp

from contracts.news import NewsItem, NewsSource
from db.session import utcnow


logger = logging.getLogger(__name__)


class LentaDevParser:
    base_url = "https://lenta.ru/search/v2/process"

    async def get_news(
        self,
        topic_code: str,
        bloc: str = "0",
        size: int = 20,
        query: str = "",
    ) -> list[NewsItem]:
        try:
            now = datetime.now()
            date_from = (now - timedelta(days=3)).strftime("%Y-%m-%d")
            date_to = now.strftime("%Y-%m-%d")

            params = {
                "from": "0",
                "size": str(size),
                "sort": "2",
                "title_only": "0",
                "domain": "1",
                "modified,format": "yyyy-MM-dd",
                "modified,from": date_from,
                "modified,to": date_to,
                "query": query,
            }
            if bloc != "0":
                params["bloc"] = bloc

            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept": "application/json",
            }
            timeout = aiohttp.ClientTimeout(total=15)

            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(
                    self.base_url,
                    params=params,
                    headers=headers,
                ) as response:
                    if response.status != 200:
                        logger.warning(
                            "Lenta returned HTTP %s for topic=%s",
                            response.status,
                            topic_code,
                        )
                        return []
                    data = await response.json(content_type=None)

            matches = data.get("matches", [])
            news_items = []
            for match in matches:
                docid = match.get("docid")
                url = match.get("url")
                if not docid and not url:
                    continue

                pubdate = match.get("pubdate")
                published_at = (
                    datetime.fromtimestamp(pubdate) if pubdate is not None else None
                )
                news_items.append(
                    NewsItem(
                        source_code=NewsSource.LENTA,
                        external_id=str(docid),
                        topic_code=topic_code,
                        url=url,
                        title=match.get("title", "Без заголовка"),
                        body=None,
                        image_url=match.get("image_url"),
                        image_urls=(
                            match.get("image_urls")
                            or match.get("images")
                            or match.get("image_url")
                        ),
                        published_at=published_at,
                        fetched_at=utcnow(),
                    )
                )
            return news_items
        except Exception:
            logger.exception("Ошибка парсинга Lenta для topic=%s", topic_code)
            return []

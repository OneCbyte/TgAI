import pytest

from contracts.news import NewsItem
from parsers.lenta import LentaParser


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status = status

    async def json(self, content_type=None):
        return self._payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class FakeSession:
    def __init__(self, response):
        self._response = response

    def get(self, url, params=None, headers=None):
        return self._response

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class FakeTextResponse(FakeResponse):
    def __init__(self, text, status=200):
        super().__init__({}, status=status)
        self._text = text

    async def text(self):
        return self._text


class ArticleSession(FakeSession):
    def __init__(self, api_payload, article_html):
        super().__init__(FakeResponse(api_payload))
        self._article_html = article_html

    def get(self, url, params=None, headers=None):
        if params is None:
            return FakeTextResponse(self._article_html)
        return self._response


class FailingSession:
    def get(self, url, params=None, headers=None):
        raise RuntimeError("network down")

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


def _patch_client_session(monkeypatch, factory):
    monkeypatch.setattr("aiohttp.ClientSession", factory)


@pytest.mark.asyncio
async def test_lenta_fetches_article_when_search_text_is_missing(monkeypatch):
    payload = {
        "matches": [
            {
                "docid": "article-1",
                "url": "https://lenta.ru/news/article-1/",
                "title": "Short title",
                "snippet": "Short lead",
            }
        ]
    }
    page = (
        '<div class="topic-body__content _news">'
        '<p class="topic-body__content-text">Полная деталь статьи.</p>'
        "</div>"
    )
    _patch_client_session(
        monkeypatch,
        lambda timeout=None, headers=None: ArticleSession(payload, page),
    )

    items = await LentaParser().get_news("russia")

    assert len(items) == 1
    assert items[0].body == "Полная деталь статьи."


def test_lenta_extracts_article_body_from_page():
    page = (
        '<div class="topic-body__content _news">'
        '<p class="topic-body__content-text">Первая &amp; деталь.</p>'
        '<p class="topic-body__content-text">Вторая деталь.</p>'
        "</div>"
    )

    assert LentaParser()._extract_article_body(page) == (
        "Первая & деталь. Вторая деталь."
    )


@pytest.mark.asyncio
async def test_lenta_parses_matches_to_news_items(monkeypatch, lenta_fixture):
    payload = {
        "matches": [
            {
                "docid": "1",
                "url": "https://lenta.ru/1",
                "title": "Title one",
                "text": "<p>Full <b>body</b> text</p>",
                "snippet": "Lead <b>snippet</b>",
                "image_url": "https://img/1.jpg",
            },
            {
                "docid": "2",
                "url": "https://lenta.ru/2",
                "title": "Title two",
                "snippet": "Short snippet",
            },
            {"no_docid_no_url": True, "title": "skipped"},
        ]
    }
    _patch_client_session(
        monkeypatch,
        lambda timeout=None, headers=None: FakeSession(FakeResponse(payload)),
    )

    items = await LentaParser().get_news("russia")

    assert len(items) == 2
    assert all(isinstance(item, NewsItem) for item in items)
    assert items[0].external_id == "1"
    assert items[0].image_url == "https://img/1.jpg"
    assert items[0].body == "Full body text"
    assert items[0].snippet == "Lead snippet"
    assert items[1].body == "Short snippet"
    assert items[1].snippet == "Short snippet"


@pytest.mark.asyncio
async def test_lenta_leaves_body_empty_without_text(monkeypatch):
    payload = {
        "matches": [
            {
                "docid": "3",
                "url": "https://lenta.ru/3",
                "title": "Title three",
            }
        ]
    }
    _patch_client_session(
        monkeypatch,
        lambda timeout=None, headers=None: FakeSession(FakeResponse(payload)),
    )

    items = await LentaParser().get_news("russia")

    assert len(items) == 1
    assert items[0].body is None


@pytest.mark.asyncio
async def test_lenta_non_200_returns_empty(monkeypatch):
    _patch_client_session(
        monkeypatch,
        lambda timeout=None, headers=None: FakeSession(FakeResponse({}, status=404)),
    )
    items = await LentaParser().get_news("russia")
    assert items == []


@pytest.mark.asyncio
async def test_lenta_exception_returns_empty_without_raise(monkeypatch):
    _patch_client_session(
        monkeypatch,
        lambda timeout=None, headers=None: FailingSession(),
    )
    items = await LentaParser().get_news("russia")
    assert items == []


@pytest.mark.asyncio
async def test_lenta_paginates_up_to_max_pages(monkeypatch):
    payload = {
        "matches": [
            {"docid": "1", "url": "https://lenta.ru/1", "title": "One"},
            {"docid": "2", "url": "https://lenta.ru/2", "title": "Two"},
        ]
    }
    _patch_client_session(
        monkeypatch,
        lambda timeout=None, headers=None: FakeSession(FakeResponse(payload)),
    )

    items = await LentaParser(page_size=2, max_pages=3).get_news(
        "russia", rubric_code="1"
    )
    assert len(items) == 6

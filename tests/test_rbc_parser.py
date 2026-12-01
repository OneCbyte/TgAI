from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from contracts.news import NewsSource
from parsers.rbc import RbcParser, _parse_article_html


MSK = ZoneInfo("Europe/Moscow")

ARTICLE_HTML = """
<html>
<head>
  <meta property="og:title" content="OG title">
  <meta property="og:description" content="Краткое описание статьи">
  <meta property="og:image" content="https://s0.rbk.ru/image.jpg">
</head>
<body>
  <p>Вводный абзац.</p>
  <p>Фото: Андрей Любимов / РБК</p>
  <p class="paragraph">Первый абзац статьи.</p>
  <p class="paragraph">Второй абзац статьи.</p>
  <p>Оставайтесь на связи с РБК в «Максе» .</p>
</body>
</html>
"""


class FakeResponse:
    def __init__(self, payload=None, text=None, status=200):
        self._payload = payload
        self._text = text
        self.status = status

    async def json(self, content_type=None):
        return self._payload

    async def text(self):
        return self._text

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class FakeSession:
    def __init__(self, pages, article_html=ARTICLE_HTML):
        self.pages = pages
        self.article_html = article_html
        self.feed_calls = 0
        self.article_calls = 0

    def get(self, url, params=None):
        if params is None:
            self.article_calls += 1
            return FakeResponse(text=self.article_html)
        self.feed_calls += 1
        page = int(params.get("page", "0"))
        if page < len(self.pages):
            payload = self.pages[page]
        else:
            payload = {"items": [], "moreExists": False}
        return FakeResponse(payload=payload)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


def _item(
    *,
    item_id="rbc-1",
    title="Заголовок РБК",
    category="Финансы",
    item_type="article",
    body="",
    picture=None,
    is_paywall=False,
    pay_option="free",
    age_days=0,
):
    published = datetime.now(timezone.utc) - timedelta(days=age_days)
    return {
        "id": item_id,
        "project": "РБК",
        "project_nick": "rbcnews",
        "type": item_type,
        "category": category,
        "title": title,
        "body": body,
        "publish_date": published.astimezone(MSK).isoformat(timespec="seconds"),
        "publish_date_t": int(published.timestamp()),
        "fronturl": f"https://www.rbc.ru/finances/2026/12/01/{item_id}",
        "picture": picture,
        "is_paywall": is_paywall,
        "pay_option": pay_option,
    }


def _patch_session(monkeypatch, session):
    monkeypatch.setattr(
        "aiohttp.ClientSession",
        lambda **kwargs: session,
    )


def test_rbc_article_html_extracts_clean_body():
    parsed = _parse_article_html(ARTICLE_HTML, "https://www.rbc.ru/a")

    assert parsed["overview"] == "Краткое описание статьи"
    assert parsed["image_url"] == "https://s0.rbk.ru/image.jpg"
    assert parsed["body"] == (
        "Вводный абзац.\n\n"
        "Первый абзац статьи.\n\n"
        "Второй абзац статьи."
    )


@pytest.mark.asyncio
async def test_rbc_maps_feed_item_to_news_item(monkeypatch):
    feed = _item(
        body="Короткое описание из выдачи",
        picture="https://s0.rbk.ru/preview.jpg",
    )
    session = FakeSession([{"items": [feed], "moreExists": False}])
    _patch_session(monkeypatch, session)

    items = await RbcParser().get_news("economics", "economics")

    assert len(items) == 1
    item = items[0]
    assert item.source_code is NewsSource.RBC
    assert item.external_id == "rbc-1"
    assert item.topic_code == "economics"
    assert item.url == "https://www.rbc.ru/finances/2026/12/01/rbc-1"
    assert item.title == "Заголовок РБК"
    assert item.snippet == "Краткое описание статьи"
    assert "Первый абзац статьи." in item.body
    assert "Оставайтесь на связи" not in item.body
    assert item.image_urls == ["https://s0.rbk.ru/image.jpg"]
    assert item.published_at is not None
    assert item.published_at.tzinfo is None
    assert item.extra_data["source_name"] == "РБК"
    assert item.extra_data["rbc_category"] == "Финансы"
    assert item.extra_data["rbc_type"] == "article"


@pytest.mark.asyncio
async def test_rbc_filters_categories_for_rubric(monkeypatch):
    economics = _item(item_id="rbc-econ", category="Финансы")
    sport = _item(item_id="rbc-sport", category="Спорт")
    session = FakeSession(
        [{"items": [economics, sport], "moreExists": False}]
    )
    _patch_session(monkeypatch, session)

    items = await RbcParser().get_news("economics", "economics")

    assert [item.external_id for item in items] == ["rbc-econ"]


@pytest.mark.asyncio
async def test_rbc_all_rubric_returns_all_categories(monkeypatch):
    economics = _item(item_id="rbc-econ", category="Финансы")
    sport = _item(item_id="rbc-sport", category="Спорт")
    session = FakeSession(
        [{"items": [economics, sport], "moreExists": False}]
    )
    _patch_session(monkeypatch, session)

    items = await RbcParser().get_news("all", "all")

    assert {item.external_id for item in items} == {"rbc-econ", "rbc-sport"}


@pytest.mark.asyncio
async def test_rbc_skips_paywall_video_and_old_items(monkeypatch):
    valid = _item(item_id="rbc-valid")
    paywall = _item(item_id="rbc-paywall", is_paywall=True)
    video = _item(item_id="rbc-video", item_type="uploaded_video")
    old = _item(item_id="rbc-old", age_days=4)
    session = FakeSession(
        [
            {
                "items": [valid, paywall, video, old],
                "moreExists": False,
            }
        ]
    )
    _patch_session(monkeypatch, session)

    items = await RbcParser().get_news("all", "all")

    assert [item.external_id for item in items] == ["rbc-valid"]


@pytest.mark.asyncio
async def test_rbc_unknown_rubric_returns_empty(monkeypatch):
    session = FakeSession([{"items": [_item()], "moreExists": False}])
    _patch_session(monkeypatch, session)

    items = await RbcParser().get_news("economics", "unknown")

    assert items == []


@pytest.mark.asyncio
async def test_rbc_paginates_until_more_exists_is_false(monkeypatch):
    first = _item(item_id="rbc-page-1")
    second = _item(item_id="rbc-page-2")
    session = FakeSession(
        [
            {"items": [first], "moreExists": True},
            {"items": [second], "moreExists": False},
        ]
    )
    _patch_session(monkeypatch, session)

    items = await RbcParser(max_pages=5).get_news("all", "all")

    assert {item.external_id for item in items} == {
        "rbc-page-1",
        "rbc-page-2",
    }
    assert session.feed_calls == 2


@pytest.mark.asyncio
async def test_rbc_feed_cache_is_reused_between_rubrics(monkeypatch):
    session = FakeSession(
        [
            {
                "items": [
                    _item(item_id="rbc-econ", category="Финансы"),
                    _item(item_id="rbc-sport", category="Спорт"),
                ],
                "moreExists": False,
            }
        ]
    )
    _patch_session(monkeypatch, session)
    parser = RbcParser(max_article_fetches=0)

    await parser.get_news("economics", "economics")
    await parser.get_news("sport", "sport")

    assert session.feed_calls == 1


@pytest.mark.asyncio
async def test_rbc_article_cache_is_reused(monkeypatch):
    session = FakeSession(
        [{"items": [_item()], "moreExists": False}]
    )
    _patch_session(monkeypatch, session)
    parser = RbcParser(max_article_fetches=1)

    await parser.get_news("economics", "economics")
    await parser.get_news("economics", "economics")

    assert session.feed_calls == 1
    assert session.article_calls == 1


@pytest.mark.asyncio
async def test_rbc_article_failure_falls_back_to_search_body(monkeypatch):
    session = FakeSession(
        [
            {
                "items": [
                    _item(
                        body="Описание из выдачи",
                        picture="https://s0.rbk.ru/preview.jpg",
                    )
                ],
                "moreExists": False,
            }
        ],
        article_html="",
    )
    _patch_session(monkeypatch, session)

    items = await RbcParser().get_news("economics", "economics")

    assert len(items) == 1
    assert items[0].body == "Описание из выдачи"
    assert items[0].snippet == "Описание из выдачи"
    assert items[0].image_urls == ["https://s0.rbk.ru/preview.jpg"]


@pytest.mark.asyncio
async def test_rbc_size_limits_result(monkeypatch):
    session = FakeSession(
        [
            {
                "items": [
                    _item(item_id="rbc-1"),
                    _item(item_id="rbc-2"),
                ],
                "moreExists": False,
            }
        ]
    )
    _patch_session(monkeypatch, session)

    items = await RbcParser().get_news("all", "all", size=1)

    assert len(items) == 1

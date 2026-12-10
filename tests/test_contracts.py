import hashlib
from datetime import datetime

from contracts.clusters import group_fingerprint
from contracts.news import NewsItem, NewsSource


def make_news_item(
    *,
    source_code: str = "lenta",
    external_id: str = "article-1",
    **extra_fields: object,
) -> NewsItem:
    return NewsItem(
        source_code=source_code,
        external_id=external_id,
        topic_code="russia",
        title="Example article",
        fetched_at=datetime(2026, 1, 1, 12, 0, 0),
        **extra_fields,
    )


def test_news_item_minimal() -> None:
    news_item = make_news_item()

    assert news_item.source_code == "lenta"
    assert news_item.external_id == "article-1"
    assert news_item.topic_code == "russia"
    assert news_item.title == "Example article"
    assert news_item.url is None
    assert news_item.body is None
    assert news_item.image_url is None
    assert news_item.published_at is None
    assert news_item._extra == {}


def test_news_item_allows_arbitrary_source_and_optional_topic() -> None:
    news_item = NewsItem(
        source_code="tg_123456",
        external_id="42",
        title="Telegram post",
        fetched_at=datetime(2026, 1, 1, 12, 0, 0),
    )

    assert news_item.source_code == "tg_123456"
    assert news_item.topic_code is None


def test_news_item_accepts_legacy_news_source_enum() -> None:
    news_item = make_news_item(source_code=NewsSource.LENTA)

    assert news_item.source_code == "lenta"
    assert isinstance(news_item.source_code, str)


def test_news_item_normalizes_multiple_image_urls() -> None:
    news_item = make_news_item(
        image_urls=[
            "https://example.test/one.jpg",
            {"url": "https://example.test/two.jpg"},
        ],
    )

    assert news_item.image_url == "https://example.test/one.jpg"
    assert news_item.image_urls == [
        "https://example.test/one.jpg",
        "https://example.test/two.jpg",
    ]


def test_news_item_accepts_legacy_image_url_list() -> None:
    news_item = make_news_item(
        image_url=["https://example.test/one.jpg", "https://example.test/two.jpg"],
    )

    assert news_item.image_url == "https://example.test/one.jpg"
    assert news_item.image_urls == [
        "https://example.test/one.jpg",
        "https://example.test/two.jpg",
    ]


def test_news_item_dedup_hash_stable() -> None:
    first = make_news_item()
    same = make_news_item()
    different = make_news_item(external_id="article-2")

    expected = hashlib.sha256(b"lenta|article-1").hexdigest()

    assert first.dedup_hash() == same.dedup_hash()
    assert first.dedup_hash() == expected
    assert first.dedup_hash() != different.dedup_hash()


def test_news_item_extra_fields() -> None:
    news_item = make_news_item(rating=5)

    assert news_item._extra == {"rating": 5}


def test_group_fingerprint_stable() -> None:
    first = group_fingerprint("russia", ["article-2", "article-1"])
    same_order = group_fingerprint("russia", ["article-2", "article-1"])
    different_order = group_fingerprint("russia", ["article-1", "article-2"])

    assert first == same_order
    assert first == different_order
    assert len(first) == 64

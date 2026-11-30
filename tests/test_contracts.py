from datetime import datetime

import pytest

from contracts.clusters import (
    ClusterValidationError,
    analysis_fingerprint,
    validate_cluster_response,
)
from contracts.news import NewsItem, NewsSource


def make_news_item(
    *,
    source_code: NewsSource = NewsSource.LENTA,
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

    assert news_item.source_code is NewsSource.LENTA
    assert news_item.external_id == "article-1"
    assert news_item.topic_code == "russia"
    assert news_item.title == "Example article"
    assert news_item.url is None
    assert news_item.body is None
    assert news_item.image_url is None
    assert news_item.published_at is None
    assert news_item._extra == {}


def test_news_item_normalizes_multiple_image_urls() -> None:
    news_item = make_news_item(
        image_urls=["https://example.test/one.jpg", {"url": "https://example.test/two.jpg"}],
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

    assert first.dedup_hash() == same.dedup_hash()
    assert first.dedup_hash() != different.dedup_hash()


def test_news_item_extra_fields() -> None:
    news_item = make_news_item(rating=5)

    assert news_item._extra == {"rating": 5}


def test_cluster_response_valid() -> None:
    response = validate_cluster_response(
        {
            "clusters": [
                {
                    "summary": "Example event",
                    "item_indexes": [0, 2],
                },
                {
                    "summary": "Another event",
                    "item_indexes": [1],
                },
            ]
        },
        batch_size=3,
    )

    assert len(response.clusters) == 2
    assert response.clusters[0].item_indexes == [0, 2]
    assert response.clusters[0].items == []
    assert response.clusters[0].facts == []


def test_cluster_response_preserves_facts() -> None:
    response = validate_cluster_response(
        {
            "clusters": [
                {
                    "summary": "Example event",
                    "item_indexes": [0],
                    "facts": ["Факт из Lenta", "Факт из TG-пресета"],
                }
            ]
        },
        batch_size=1,
    )

    assert response.clusters[0].facts == [
        "Факт из Lenta",
        "Факт из TG-пресета",
    ]


def test_cluster_response_rejects_blank_fact() -> None:
    with pytest.raises(ClusterValidationError):
        validate_cluster_response(
            {
                "clusters": [
                    {
                        "summary": "Example event",
                        "item_indexes": [0],
                        "facts": ["   "],
                    }
                ]
            },
            batch_size=1,
        )


def test_cluster_response_bad_index() -> None:
    with pytest.raises(ClusterValidationError):
        validate_cluster_response(
            {"clusters": [{"summary": "Example event", "item_indexes": [2]}]},
            batch_size=2,
        )


def test_cluster_response_dup_index() -> None:
    with pytest.raises(ClusterValidationError):
        validate_cluster_response(
            {
                "clusters": [
                    {"summary": "First event", "item_indexes": [0]},
                    {"summary": "Second event", "item_indexes": [0]},
                ]
            },
            batch_size=1,
        )


def test_analysis_fingerprint_stable() -> None:
    first = analysis_fingerprint("russia", ["article-2", "article-1"])
    same_order = analysis_fingerprint("russia", ["article-2", "article-1"])
    different_order = analysis_fingerprint("russia", ["article-1", "article-2"])

    assert first == same_order
    assert first == different_order
    assert len(first) == 64

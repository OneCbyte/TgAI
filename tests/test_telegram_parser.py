from datetime import datetime, timedelta, timezone

import pytest

from contracts.interfaces import NewsParser
from parsers.registry import create_parser
from parsers.telegram import TelegramParser


class FloodWaitError(Exception):
    def __init__(self, seconds: float) -> None:
        super().__init__("flood wait")
        self.seconds = seconds


class FakeMessage:
    def __init__(
        self,
        message_id: int,
        text: str = "",
        *,
        date: datetime | None = None,
        media: object | None = None,
        fwd_from: object | None = None,
        grouped_id: int | None = None,
        views: int | None = 10,
        forwards: int | None = 2,
        action: object | None = None,
    ) -> None:
        self.id = message_id
        self.text = text
        self.date = date or datetime(
            2026,
            1,
            1,
            12,
            0,
            tzinfo=timezone.utc,
        )
        self.media = media
        self.fwd_from = fwd_from
        self.grouped_id = grouped_id
        self.views = views
        self.forwards = forwards
        self.action = action


class FakeTelegramClient:
    def __init__(
        self,
        messages: list[FakeMessage],
        *,
        fail_flood_once: bool = False,
    ) -> None:
        self.messages = list(messages)
        self.fail_flood_once = fail_flood_once
        self.calls: list[tuple[object, dict]] = []

    async def iter_messages(self, entity, **kwargs):
        self.calls.append((entity, dict(kwargs)))
        if self.fail_flood_once:
            self.fail_flood_once = False
            raise FloodWaitError(0)

        min_id = kwargs.get("min_id") or 0
        limit = kwargs.get("limit")
        selected = [
            message for message in self.messages if message.id > min_id
        ]
        if kwargs.get("reverse"):
            selected.sort(key=lambda message: message.id)
        else:
            selected.sort(key=lambda message: message.id, reverse=True)
        if limit is not None:
            selected = selected[:limit]
        for message in selected:
            yield message


def _parser(client: FakeTelegramClient, **overrides) -> TelegramParser:
    return TelegramParser(
        source_code="tg_123",
        channel_id=123,
        username="@demo",
        channel_title="Demo channel",
        client=client,
        **overrides,
    )


@pytest.mark.asyncio
async def test_maps_message_to_news_item() -> None:
    message = FakeMessage(
        10,
        "\n\nЗаголовок новости\nПолный текст поста",
        views=42,
        forwards=7,
    )
    parser = _parser(FakeTelegramClient([message]))

    items, cursor = await parser.fetch_after(None)

    assert cursor == 10
    assert len(items) == 1
    item = items[0]
    assert item.source_code == "tg_123"
    assert item.external_id == "123:10"
    assert item.topic_code is None
    assert item.url == "https://t.me/demo/10"
    assert item.title == "Заголовок новости"
    assert item.body == "Заголовок новости\nПолный текст поста"
    assert item.snippet == "Заголовок новости\nПолный текст поста"
    assert item.published_at is not None
    assert item.published_at.tzinfo is not None
    assert item.published_at.utcoffset() == timedelta(0)
    assert item.extra_data == {
        "username": "demo",
        "channel_title": "Demo channel",
        "views": 42,
        "forwards": 7,
        "grouped_id": None,
        "is_forward": False,
    }


@pytest.mark.asyncio
async def test_incremental_fetch_uses_min_id_and_returns_cursor() -> None:
    client = FakeTelegramClient(
        [
            FakeMessage(message_id, f"Новость {message_id}")
            for message_id in range(1, 6)
        ]
    )
    parser = _parser(client)

    first_items, first_cursor = await parser.fetch_after(None, limit=3)
    assert [item.external_id for item in first_items] == [
        "123:3",
        "123:4",
        "123:5",
    ]
    assert first_cursor == 5
    assert "min_id" not in client.calls[0][1]

    client.messages.extend(
        [FakeMessage(6, "Новость 6"), FakeMessage(7, "Новость 7")]
    )
    second_items, second_cursor = await parser.fetch_after(first_cursor)

    assert [item.external_id for item in second_items] == ["123:6", "123:7"]
    assert second_cursor == 7
    assert client.calls[1][1]["min_id"] == 5
    assert client.calls[1][1]["reverse"] is True


@pytest.mark.asyncio
async def test_filters_service_empty_media_forwards_and_ads() -> None:
    messages = [
        FakeMessage(1, "service", action=object()),
        FakeMessage(2, "", media=object()),
        FakeMessage(3, "forwarded", fwd_from=object()),
        FakeMessage(
            4,
            "Скидка 50% https://a.test https://b.test",
        ),
        FakeMessage(5, "Обычная новость https://a.test"),
        FakeMessage(6, "Подпись к фото", media=object()),
    ]
    parser = _parser(FakeTelegramClient(messages))

    items, _ = await parser.fetch_after(None)
    assert [item.external_id for item in items] == ["123:5", "123:6"]

    with_forwards = _parser(
        FakeTelegramClient(messages),
        include_forwards=True,
    )
    forwarded_items, _ = await with_forwards.fetch_after(None)
    assert "123:3" in [item.external_id for item in forwarded_items]


@pytest.mark.asyncio
async def test_album_is_one_item_from_first_message() -> None:
    client = FakeTelegramClient(
        [
            FakeMessage(20, "Текст альбома", grouped_id=55),
            FakeMessage(21, "Второй кадр", grouped_id=55, media=object()),
            FakeMessage(22, "Следующий пост"),
            FakeMessage(30, "", grouped_id=77),
            FakeMessage(31, "Подпись второго кадра", grouped_id=77),
        ]
    )
    parser = _parser(client)

    items, cursor = await parser.fetch_after(None)

    assert cursor == 31
    assert [item.external_id for item in items] == ["123:20", "123:22"]
    assert items[0].body == "Текст альбома"


@pytest.mark.asyncio
async def test_flood_wait_is_retried_without_raising() -> None:
    client = FakeTelegramClient(
        [FakeMessage(1, "Новость")],
        fail_flood_once=True,
    )
    parser = _parser(client)

    items, cursor = await parser.fetch_after(None)

    assert [item.external_id for item in items] == ["123:1"]
    assert cursor == 1
    assert len(client.calls) == 2


def test_registry_creates_telegram_parser_from_config() -> None:
    parser = create_parser(
        "tg_123",
        kind="telegram",
        config={
            "channel_id": 123,
            "username": "demo",
            "channel_title": "Demo channel",
        },
    )

    assert isinstance(parser, TelegramParser)
    assert isinstance(parser, NewsParser)
    assert parser.source_code == "tg_123"
    assert parser.channel_id == 123

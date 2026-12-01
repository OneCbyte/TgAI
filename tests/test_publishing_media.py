import asyncio
from types import SimpleNamespace

from worker.publishing import _draft_images, _send_post


class FakeBot:
    def __init__(self) -> None:
        self.media_groups = []
        self.photos = []
        self.messages = []

    async def send_media_group(self, chat_id, media):
        self.media_groups.append((chat_id, media))
        return [SimpleNamespace(message_id=index + 1) for index, _ in enumerate(media)]

    async def send_photo(self, chat_id, photo, caption=None, parse_mode=None):
        self.photos.append((chat_id, photo, caption, parse_mode))
        return SimpleNamespace(message_id=1)

    async def send_message(self, chat_id, text, parse_mode=None, **kwargs):
        self.messages.append((chat_id, text, parse_mode))
        return SimpleNamespace(message_id=1)


def test_draft_images_supports_lists_and_legacy_fields() -> None:
    draft = SimpleNamespace(
        image_file_ids=["file-1", "file-2"],
        image_file_id="file-1",
        image_urls=["https://example.test/one.jpg"],
        image_url="https://example.test/one.jpg",
    )

    assert _draft_images(draft) == [
        "file-1",
        "file-2",
        "https://example.test/one.jpg",
    ]


def test_send_post_splits_long_caption_from_photo() -> None:
    bot = FakeBot()
    long_text = "Ж" * 1500
    draft = SimpleNamespace(
        id=1,
        text=long_text,
        image_file_ids=["file-1"],
        image_file_id="file-1",
        image_urls=None,
        image_url=None,
    )
    channel = SimpleNamespace(tg_channel_id=-100123)

    result = asyncio.run(
        _send_post(
            {"bot": bot},
            draft,
            channel,
            long_text,
            "text",
        )
    )

    assert bot.messages == [(-100123, long_text, "HTML")]
    assert bot.photos[0][2] is None
    assert result.message_id == 1


def test_send_post_sends_all_images_as_an_album() -> None:
    bot = FakeBot()
    draft = SimpleNamespace(
        id=1,
        text="Post caption",
        image_file_ids=["file-1", "file-2", "file-3"],
        image_file_id="file-1",
        image_urls=None,
        image_url=None,
    )
    channel = SimpleNamespace(tg_channel_id=-100123)

    result = asyncio.run(
        _send_post(
            {"bot": bot},
            draft,
            channel,
            "Post caption",
            "photo",
        )
    )

    assert len(bot.media_groups) == 1
    chat_id, media = bot.media_groups[0]
    assert chat_id == -100123
    assert [item.media for item in media] == ["file-1", "file-2", "file-3"]
    assert media[0].caption == "Post caption"
    assert media[1].caption is None
    assert result.message_id == 1

import pytest

from bot import previews
from db import repos


async def _channel_and_draft(session_factory, make_channel, **draft_kwargs):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=910001, tg_channel_id=-100910000001
        )
        draft_id = await repos.create_draft(
            session,
            channel.id,
            None,
            "hello text",
            source="manual",
            **draft_kwargs,
        )
        await session.commit()
        return channel.id, channel.title, draft_id


async def _fanout(session_factory, mock_bot, draft_id, label):
    async with session_factory() as session:
        sent = await previews.fanout_draft_preview(
            mock_bot, session, draft_id, "hello text", 1, label
        )
        await session.commit()
    return sent


@pytest.mark.asyncio
async def test_preview_single_photo_sends_photo(session_factory, make_channel, mock_bot):
    _, label, draft_id = await _channel_and_draft(
        session_factory, make_channel, image_file_ids=["file-1"]
    )

    sent = await _fanout(session_factory, mock_bot, draft_id, label)

    assert sent == 1
    mock_bot.send_photo.assert_awaited_once()
    mock_bot.send_message.assert_not_awaited()

    kwargs = mock_bot.send_photo.await_args.kwargs
    assert kwargs["photo"] == "file-1"
    assert "hello text" in kwargs["caption"]
    assert kwargs["reply_markup"] is not None
    callbacks = [
        button.callback_data
        for row in kwargs["reply_markup"].inline_keyboard
        for button in row
    ]
    assert f"draft:stylize:{draft_id}" in callbacks


@pytest.mark.asyncio
async def test_preview_generated_draft_has_no_stylize_button(
    session_factory,
    make_channel,
    mock_bot,
):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=910003, tg_channel_id=-100910000003
        )
        draft_id = await repos.create_draft(
            session,
            channel.id,
            None,
            "generated text",
            source="generated",
        )
        await session.commit()
        label = channel.title

    async with session_factory() as session:
        sent = await previews.fanout_draft_preview(
            mock_bot, session, draft_id, "generated text", 1, label
        )
        await session.commit()

    assert sent == 1
    callbacks = [
        button.callback_data
        for row in mock_bot.send_message.await_args.kwargs[
            "reply_markup"
        ].inline_keyboard
        for button in row
    ]
    assert all(not callback.startswith("draft:stylize:") for callback in callbacks)


@pytest.mark.asyncio
async def test_preview_multiple_photos_notes_extra(
    session_factory, make_channel, mock_bot
):
    _, label, draft_id = await _channel_and_draft(
        session_factory, make_channel, image_file_ids=["file-1", "file-2", "file-3"]
    )

    sent = await _fanout(session_factory, mock_bot, draft_id, label)

    assert sent == 1
    mock_bot.send_photo.assert_awaited_once()
    kwargs = mock_bot.send_photo.await_args.kwargs
    assert kwargs["photo"] == "file-1"
    assert "+2 фото ещё" in kwargs["caption"]


@pytest.mark.asyncio
async def test_preview_no_images_sends_text(session_factory, make_channel, mock_bot):
    _, label, draft_id = await _channel_and_draft(session_factory, make_channel)

    sent = await _fanout(session_factory, mock_bot, draft_id, label)

    assert sent == 1
    mock_bot.send_photo.assert_not_awaited()
    mock_bot.send_message.assert_awaited_once()
    assert mock_bot.send_message.await_args.kwargs["reply_markup"] is not None


@pytest.mark.asyncio
async def test_preview_source_link_is_hyperlink(
    session_factory, make_channel, mock_bot
):
    links = [
        {"source_name": "Lenta.ru", "url": "https://lenta.ru/1"}
    ]
    _, label, draft_id = await _channel_and_draft(
        session_factory,
        make_channel,
        source_links=links,
    )

    sent = await _fanout(session_factory, mock_bot, draft_id, label)

    assert sent == 1
    kwargs = mock_bot.send_message.await_args.kwargs
    assert kwargs["parse_mode"] == "HTML"
    assert '<a href="https://lenta.ru/1">Lenta.ru</a>' in kwargs["text"]
    assert " — https://lenta.ru/1" not in kwargs["text"]


@pytest.mark.asyncio
async def test_preview_photo_caption_source_link_is_hyperlink(
    session_factory, make_channel, mock_bot
):
    links = [
        {"source_name": "Lenta.ru", "url": "https://lenta.ru/1"}
    ]
    _, label, draft_id = await _channel_and_draft(
        session_factory,
        make_channel,
        image_file_ids=["file-1"],
        source_links=links,
    )

    sent = await _fanout(session_factory, mock_bot, draft_id, label)

    assert sent == 1
    kwargs = mock_bot.send_photo.await_args.kwargs
    assert kwargs["parse_mode"] == "HTML"
    assert '<a href="https://lenta.ru/1">Lenta.ru</a>' in kwargs["caption"]
    assert " — https://lenta.ru/1" not in kwargs["caption"]


@pytest.mark.asyncio
async def test_preview_photo_failure_falls_back_to_text(
    session_factory, make_channel, mock_bot
):
    from unittest.mock import AsyncMock

    _, label, draft_id = await _channel_and_draft(
        session_factory, make_channel, image_file_ids=["bad-file-id"]
    )
    mock_bot.send_photo = AsyncMock(side_effect=Exception("photo unavailable"))

    sent = await _fanout(session_factory, mock_bot, draft_id, label)

    assert sent == 1
    mock_bot.send_message.assert_awaited_once()
    assert mock_bot.send_message.await_args.kwargs["reply_markup"] is not None


@pytest.mark.asyncio
async def test_preview_long_caption_trimmed_to_1024(
    session_factory, make_channel, mock_bot
):
    long_text = "word " * 300
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=910002, tg_channel_id=-100910000002
        )
        draft_id = await repos.create_draft(
            session,
            channel.id,
            None,
            long_text,
            source="manual",
            image_file_ids=["file-1"],
        )
        await session.commit()
        label = channel.title

    async with session_factory() as session:
        sent = await previews.fanout_draft_preview(
            mock_bot, session, draft_id, long_text, 1, label
        )
        await session.commit()

    assert sent == 1
    kwargs = mock_bot.send_photo.await_args.kwargs
    from bot.render import utf16_len

    assert utf16_len(kwargs["caption"]) <= 1024
    assert "при публикации уйдёт отдельным сообщением" in kwargs["caption"]

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select

from bot import handlers_new_post
from db import models as m
from db import repos


def _state(data):
    state = AsyncMock()
    state.get_data = AsyncMock(return_value=data)
    state.update_data = AsyncMock()
    state.set_state = AsyncMock()
    state.clear = AsyncMock()
    return state


def _photo(file_id):
    return SimpleNamespace(file_id=file_id)


@pytest.mark.asyncio
async def test_no_draft_created_before_done(session_factory, monkeypatch):
    monkeypatch.setattr(handlers_new_post, "session_factory", session_factory)
    state = _state(
        {
            "new_post_channel_label": "Test channel",
            "new_post_text_parts": [],
            "new_post_image_file_ids": [],
        }
    )
    message = SimpleNamespace(text="hello", photo=None, caption=None, answer=AsyncMock())

    await handlers_new_post.collect_new_post_content(message, state)

    async with session_factory() as session:
        count = await session.scalar(select(func.count(m.Draft.id)))
        await session.commit()
    assert count == 0


@pytest.mark.asyncio
async def test_finish_creates_manual_draft(
    session_factory, make_channel, monkeypatch
):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=880001, tg_channel_id=-100880000001)
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(handlers_new_post, "session_factory", session_factory)
    monkeypatch.setattr(
        handlers_new_post, "fanout_draft_preview", AsyncMock(return_value=0)
    )

    state = _state(
        {
            "new_post_channel_id": channel_id,
            "new_post_channel_label": "Test channel",
            "new_post_text_parts": ["hello"],
            "new_post_image_file_ids": ["file-1", "file-2"],
        }
    )
    callback = SimpleNamespace(
        from_user=SimpleNamespace(id=880001, username=None, first_name="A"),
        message=SimpleNamespace(chat=SimpleNamespace(id=880001), answer=AsyncMock()),
        answer=AsyncMock(),
    )
    bot = AsyncMock()

    await handlers_new_post.finish_new_post(callback, state, bot)

    async with session_factory() as session:
        draft = await session.scalar(
            select(m.Draft).where(m.Draft.channel_id == channel_id)
        )
        await session.commit()

    assert draft.grouped_news_id is None
    assert draft.source == "manual"
    assert draft.text == "hello"
    assert draft.image_file_ids == ["file-1", "file-2"]
    assert draft.created_by_client_id is not None


@pytest.mark.asyncio
async def test_collect_photo_with_caption(monkeypatch):
    state = _state(
        {
            "new_post_channel_label": "Test channel",
            "new_post_text_parts": [],
            "new_post_image_file_ids": [],
        }
    )
    message = SimpleNamespace(
        text=None,
        photo=[_photo("f1"), _photo("f2")],
        caption="caption text",
        answer=AsyncMock(),
    )
    await handlers_new_post.collect_new_post_content(message, state)

    kwargs = state.update_data.call_args.kwargs
    assert kwargs["new_post_text_parts"] == ["caption text"]
    assert kwargs["new_post_image_file_ids"] == ["f2"]


@pytest.mark.asyncio
async def test_collect_photo_without_text(monkeypatch):
    state = _state(
        {
            "new_post_channel_label": "Test channel",
            "new_post_text_parts": [],
            "new_post_image_file_ids": [],
        }
    )
    message = SimpleNamespace(
        text=None, photo=[_photo("f1")], caption=None, answer=AsyncMock()
    )
    await handlers_new_post.collect_new_post_content(message, state)

    kwargs = state.update_data.call_args.kwargs
    assert kwargs["new_post_text_parts"] == []
    assert kwargs["new_post_image_file_ids"] == ["f1"]


@pytest.mark.asyncio
async def test_collect_multiple_photos_accumulate(monkeypatch):
    state = _state(
        {
            "new_post_channel_label": "Test channel",
            "new_post_text_parts": [],
            "new_post_image_file_ids": [],
        }
    )
    message = SimpleNamespace(
        text=None, photo=[_photo("f1")], caption=None, answer=AsyncMock()
    )
    await handlers_new_post.collect_new_post_content(message, state)
    assert state.update_data.call_args.kwargs["new_post_image_file_ids"] == ["f1"]

    # Simulate the accumulated state for a second photo.
    state.get_data = AsyncMock(
        return_value={
            "new_post_channel_label": "Test channel",
            "new_post_text_parts": [],
            "new_post_image_file_ids": ["f1"],
        }
    )
    message2 = SimpleNamespace(
        text=None, photo=[_photo("f2")], caption=None, answer=AsyncMock()
    )
    await handlers_new_post.collect_new_post_content(message2, state)
    assert state.update_data.call_args.kwargs["new_post_image_file_ids"] == ["f1", "f2"]


@pytest.mark.asyncio
async def test_cancel_clears_fsm():
    state = _state({"new_post_channel_label": "Test channel"})
    callback = SimpleNamespace(
        answer=AsyncMock(), message=SimpleNamespace(answer=AsyncMock())
    )
    await handlers_new_post.cancel_new_post(callback, state)
    state.clear.assert_awaited_once()


@pytest.mark.asyncio
async def test_multiple_manual_drafts_no_conflict(session_factory, make_channel):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=880011, tg_channel_id=-100880000011)
        await session.commit()

        first = await repos.create_draft(
            session, channel.id, None, "first", source="manual"
        )
        second = await repos.create_draft(
            session, channel.id, None, "second", source="manual"
        )
        await session.commit()

    assert first != second

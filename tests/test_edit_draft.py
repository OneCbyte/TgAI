from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bot import handlers_drafts
from bot.keyboards_draft import edit_draft_keyboard
from db import models as m
from db import repos


@pytest.mark.asyncio
async def test_text_only_edit_preserves_images(
    session_factory, make_channel, monkeypatch
):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=920001, tg_channel_id=-100920000001
        )
        draft_id = await repos.create_draft(
            session,
            channel.id,
            None,
            "old text",
            source="manual",
            image_file_ids=["file-1", "file-2"],
            created_by_client_id=channel.created_by_client_id,
        )
        await session.commit()

    monkeypatch.setattr(handlers_drafts, "session_factory", session_factory)
    monkeypatch.setattr(
        handlers_drafts, "refresh_draft_previews", AsyncMock(return_value=None)
    )

    state = AsyncMock()
    state.get_data = AsyncMock(
        return_value={"draft_id": draft_id, "channel_title": "Test channel"}
    )
    state.clear = AsyncMock()

    message = SimpleNamespace(
        photo=None,
        text="new text",
        caption=None,
        from_user=SimpleNamespace(id=920001, username=None, first_name="A"),
        chat=SimpleNamespace(id=920001),
        answer=AsyncMock(),
    )
    bot = AsyncMock()

    await handlers_drafts.receive_draft_content(message, state, bot)

    async with session_factory() as session:
        draft = await session.get(m.Draft, draft_id)
        await session.commit()

    assert draft.text == "new text"
    assert draft.image_file_ids == ["file-1", "file-2"]


def test_edit_draft_keyboard_has_cancel_button():
    keyboard = edit_draft_keyboard(42)

    button = keyboard.inline_keyboard[0][0]
    assert button.text == "✖️ Отмена"
    assert button.callback_data == "draft:edit_cancel:42"


@pytest.mark.asyncio
async def test_cancel_edit_clears_state_without_touching_draft(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=920002,
            tg_channel_id=-100920000002,
        )
        draft_id = await repos.create_draft(
            session,
            channel.id,
            None,
            "keep this text",
            source="manual",
            created_by_client_id=channel.created_by_client_id,
        )
        await session.commit()

    state = AsyncMock()
    state.get_data = AsyncMock(
        return_value={
            "draft_id": draft_id,
            "channel_title": "Test channel",
        }
    )
    callback = SimpleNamespace(
        data=f"draft:edit_cancel:{draft_id}",
        answer=AsyncMock(),
        message=SimpleNamespace(
            edit_text=AsyncMock(),
            answer=AsyncMock(),
        ),
    )

    await handlers_drafts.cancel_edit_draft(callback, state)

    state.clear.assert_awaited_once()
    callback.answer.assert_awaited_once_with("Редактирование отменено")
    callback.message.edit_text.assert_awaited_once_with(
        "Канал «Test channel»: редактирование отменено."
    )
    async with session_factory() as session:
        draft = await session.get(m.Draft, draft_id)
    assert draft.text == "keep this text"


@pytest.mark.asyncio
async def test_stale_cancel_does_not_clear_active_edit():
    state = AsyncMock()
    state.get_data = AsyncMock(
        return_value={
            "draft_id": 2,
            "channel_title": "Test channel",
        }
    )
    callback = SimpleNamespace(
        data="draft:edit_cancel:1",
        answer=AsyncMock(),
        message=SimpleNamespace(
            edit_text=AsyncMock(),
            answer=AsyncMock(),
        ),
    )

    await handlers_drafts.cancel_edit_draft(callback, state)

    state.clear.assert_not_awaited()
    callback.answer.assert_awaited_once_with(
        "Это редактирование уже неактивно",
        show_alert=True,
    )

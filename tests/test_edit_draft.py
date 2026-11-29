from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bot import handlers_drafts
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
            created_by_client_id=channel.client_id,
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

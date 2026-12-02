from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bot import channel_sync
from db import repos


@pytest.mark.asyncio
async def test_sync_active_channel_identity_updates_name(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 997001
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100997000001,
            title="Old title",
            username="old_name",
        )
        await repos.set_active_channel(session, channel.created_by_client_id, channel.id)
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(channel_sync, "session_factory", session_factory)
    bot = SimpleNamespace(
        get_chat=AsyncMock(
            return_value=SimpleNamespace(
                title="New title",
                username="new_name",
            )
        )
    )
    user = SimpleNamespace(
        id=tg_user_id,
        username="tester",
        first_name="Tester",
    )

    await channel_sync.sync_active_channel_identity(
        bot,
        user,
        tg_user_id,
    )

    async with session_factory() as session:
        refreshed = await repos.get_channel_by_id(session, channel_id)
    assert refreshed.title == "New title"
    assert refreshed.username == "@new_name"


@pytest.mark.asyncio
async def test_sync_active_channel_identity_keeps_old_name_on_error(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 997002
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100997000002,
            title="Stable title",
            username="stable_name",
        )
        await repos.set_active_channel(session, channel.created_by_client_id, channel.id)
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(channel_sync, "session_factory", session_factory)
    bot = SimpleNamespace(
        get_chat=AsyncMock(side_effect=RuntimeError("chat not found"))
    )
    user = SimpleNamespace(
        id=tg_user_id,
        username="tester",
        first_name="Tester",
    )

    await channel_sync.sync_active_channel_identity(
        bot,
        user,
        tg_user_id,
    )

    async with session_factory() as session:
        refreshed = await repos.get_channel_by_id(session, channel_id)
    assert refreshed.title == "Stable title"
    assert refreshed.username == "stable_name"

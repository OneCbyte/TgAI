from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bot import handlers_connect
from db import repos


def _callback(channel_id: int, user_id: int):
    return SimpleNamespace(
        data=f"channel:activate:{channel_id}",
        from_user=SimpleNamespace(id=user_id, username=None, first_name="A"),
        message=SimpleNamespace(
            chat=SimpleNamespace(id=user_id),
            edit_text=AsyncMock(),
        ),
        answer=AsyncMock(),
    )


@pytest.mark.asyncio
async def test_activate_already_selected_channel_shows_notice(
    session_factory,
    make_client,
    make_channel,
    monkeypatch,
):
    tg_user_id = 990001
    async with session_factory() as session:
        client_id = await make_client(
            session,
            tg_user_id=tg_user_id,
            tg_chat_id=tg_user_id,
        )
        channel = await make_channel(
            session,
            owner_client_id=client_id,
            tg_user_id=tg_user_id,
            tg_channel_id=-100990000001,
        )
        await repos.set_active_channel(session, client_id, channel.id)
        await session.commit()
        channel_id = channel.id
        channel_title = channel.title

    monkeypatch.setattr(
        handlers_connect,
        "session_factory",
        session_factory,
    )
    callback = _callback(channel_id, tg_user_id)

    await handlers_connect.activate_channel(callback)

    callback.answer.assert_awaited_once_with(
        f"Канал «{channel_title}» уже добавлен и выбран",
        show_alert=True,
    )
    callback.message.edit_text.assert_not_awaited()


@pytest.mark.asyncio
async def test_activate_another_channel_switches_and_refreshes_list(
    session_factory,
    make_client,
    make_channel,
    monkeypatch,
):
    tg_user_id = 990002
    async with session_factory() as session:
        client_id = await make_client(
            session,
            tg_user_id=tg_user_id,
            tg_chat_id=tg_user_id,
        )
        first = await make_channel(
            session,
            owner_client_id=client_id,
            tg_user_id=tg_user_id,
            tg_channel_id=-100990000002,
            title="First",
        )
        second = await make_channel(
            session,
            owner_client_id=client_id,
            tg_user_id=tg_user_id,
            tg_channel_id=-100990000003,
            title="Second",
        )
        await repos.set_active_channel(session, client_id, first.id)
        await session.commit()
        second_id = second.id

    monkeypatch.setattr(
        handlers_connect,
        "session_factory",
        session_factory,
    )
    callback = _callback(second_id, tg_user_id)

    await handlers_connect.activate_channel(callback)

    callback.message.edit_text.assert_awaited_once()
    callback.answer.assert_awaited_once_with("Текущий канал: Second")
    async with session_factory() as session:
        active = await repos.resolve_active_channel(session, client_id)
    assert active is not None
    assert active.id == second_id

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.enums import ChatMemberStatus

from bot import handlers_connect
from bot.keyboards import active_channel_keyboard
from bot.states import UnlinkStates
from db import repos


def _callback(data: str, user_id: int):
    return SimpleNamespace(
        data=data,
        from_user=SimpleNamespace(
            id=user_id,
            username=None,
            first_name="A",
        ),
        message=SimpleNamespace(
            chat=SimpleNamespace(id=user_id),
            edit_text=AsyncMock(),
            answer=AsyncMock(),
        ),
        answer=AsyncMock(),
    )


def _callbacks(keyboard):
    return {
        button.callback_data
        for row in keyboard.inline_keyboard
        for button in row
    }


def _buttons(keyboard):
    return [
        button
        for row in keyboard.inline_keyboard
        for button in row
    ]


def test_channel_list_opens_channel_card():
    first = SimpleNamespace(id=1, title="First", username="@first")
    second = SimpleNamespace(id=2, title="Second", username="@second")

    keyboard = active_channel_keyboard([first, second], first.id)

    assert "channel:view:1" in _callbacks(keyboard)
    assert "channel:view:2" in _callbacks(keyboard)
    assert "channel:activate:2" not in _callbacks(keyboard)


@pytest.mark.asyncio
async def test_channel_card_switches_channel_and_shows_description(
    session_factory,
    make_client,
    make_channel,
    monkeypatch,
):
    tg_user_id = 990101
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
            tg_channel_id=-100990001001,
            title="First",
            username="@first",
        )
        second = await make_channel(
            session,
            owner_client_id=client_id,
            tg_user_id=tg_user_id,
            tg_channel_id=-100990001002,
            title="Second",
            username="@second",
        )
        await repos.set_active_channel(session, client_id, first.id)
        await session.commit()
        second_id = second.id
        second_tg_id = second.tg_channel_id

    monkeypatch.setattr(
        handlers_connect,
        "session_factory",
        session_factory,
    )
    bot = SimpleNamespace(
        get_chat=AsyncMock(
            return_value=SimpleNamespace(
                title="Second live",
                username="second_live",
                description="Описание тестового канала",
            )
        )
    )
    callback = _callback(f"channel:view:{second_id}", tg_user_id)
    state = AsyncMock()

    await handlers_connect.open_channel_card(callback, state, bot)

    bot.get_chat.assert_awaited_once_with(second_tg_id)
    text = callback.message.edit_text.await_args.args[0]
    assert "Second live" in text
    assert "@second_live" in text
    assert "Описание тестового канала" in text
    assert "владелец" in text
    keyboard = callback.message.edit_text.await_args.kwargs["reply_markup"]
    assert f"channel:unlink:{second_id}" in _callbacks(keyboard)
    assert "menu:cabinet:list" in _callbacks(keyboard)
    assert "🚪 Отключить канал" in [
        button.text for button in _buttons(keyboard)
    ]

    async with session_factory() as session:
        active = await repos.resolve_active_channel(session, client_id)
    assert active is not None
    assert active.id == second_id
    assert "Текущий канал: Second live" in callback.answer.await_args.args


@pytest.mark.asyncio
async def test_channel_card_uses_leave_label_for_admin(
    session_factory,
    make_client,
    make_channel,
    make_membership,
    monkeypatch,
):
    owner_id = 990111
    admin_id = 990112
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=owner_id,
            tg_channel_id=-100990001011,
        )
        admin_client_id = await make_client(
            session,
            tg_user_id=admin_id,
            tg_chat_id=admin_id,
        )
        await make_membership(
            session,
            channel.id,
            admin_client_id,
            role="admin",
        )
        await repos.set_active_channel(
            session,
            admin_client_id,
            channel.id,
        )
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(
        handlers_connect,
        "session_factory",
        session_factory,
    )
    bot = SimpleNamespace(
        get_chat=AsyncMock(
            return_value=SimpleNamespace(
                title="Admin channel",
                username="admin_channel",
                description="Описание",
            )
        )
    )
    callback = _callback(f"channel:view:{channel_id}", admin_id)
    state = AsyncMock()

    await handlers_connect.open_channel_card(callback, state, bot)

    keyboard = callback.message.edit_text.await_args.kwargs["reply_markup"]
    assert "🚪 Покинуть канал" in [
        button.text for button in _buttons(keyboard)
    ]
    assert "администратор" in callback.message.edit_text.await_args.args[0]


@pytest.mark.asyncio
async def test_channel_card_falls_back_without_description(
    session_factory,
    make_client,
    make_channel,
    monkeypatch,
):
    tg_user_id = 990121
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
            tg_channel_id=-100990001021,
        )
        await repos.set_active_channel(session, client_id, channel.id)
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(
        handlers_connect,
        "session_factory",
        session_factory,
    )
    bot = SimpleNamespace(
        get_chat=AsyncMock(side_effect=RuntimeError("no access"))
    )
    callback = _callback(f"channel:view:{channel_id}", tg_user_id)
    state = AsyncMock()

    await handlers_connect.open_channel_card(callback, state, bot)

    text = callback.message.edit_text.await_args.args[0]
    assert "Описание не задано или недоступно" in text
    keyboard = callback.message.edit_text.await_args.kwargs["reply_markup"]
    assert f"channel:unlink:{channel_id}" in _callbacks(keyboard)


@pytest.mark.asyncio
async def test_unlink_command_opens_current_channel_card(
    session_factory,
    make_client,
    make_channel,
    monkeypatch,
):
    tg_user_id = 990141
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
            tg_channel_id=-100990001041,
            title="Current channel",
            username="@current_channel",
        )
        await repos.set_active_channel(session, client_id, channel.id)
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(
        handlers_connect,
        "session_factory",
        session_factory,
    )
    bot = SimpleNamespace(
        get_chat=AsyncMock(
            return_value=SimpleNamespace(
                title="Current channel",
                username="current_channel",
                description="Описание текущего канала",
            )
        )
    )
    message = SimpleNamespace(
        from_user=SimpleNamespace(
            id=tg_user_id,
            username=None,
            first_name="A",
        ),
        chat=SimpleNamespace(id=tg_user_id),
        answer=AsyncMock(),
    )

    await handlers_connect.cmd_unlink(message, AsyncMock(), bot=bot)

    message.answer.assert_awaited_once()
    text = message.answer.await_args.args[0]
    assert "Описание текущего канала" in text
    keyboard = message.answer.await_args.kwargs["reply_markup"]
    assert f"channel:unlink:{channel_id}" in _callbacks(keyboard)


@pytest.mark.asyncio
async def test_owner_unlink_requires_bot_removed(
    session_factory,
    make_client,
    make_channel,
    monkeypatch,
):
    tg_user_id = 990141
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
            tg_channel_id=-100990001041,
            title="Owner channel",
            username="@owner_channel",
        )
        await repos.set_active_channel(session, client_id, channel.id)
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(
        handlers_connect,
        "session_factory",
        session_factory,
    )
    callback = _callback(f"channel:unlink:{channel_id}", tg_user_id)
    state = AsyncMock()
    bot = SimpleNamespace(
        id=999,
        get_chat_member=AsyncMock(
            return_value=SimpleNamespace(
                status=ChatMemberStatus.ADMINISTRATOR,
            )
        ),
    )

    await handlers_connect.channel_unlink(callback, state, bot)

    state.set_state.assert_not_awaited()
    callback.answer.assert_awaited()
    assert callback.answer.await_args.kwargs["show_alert"] is True
    assert "Бот всё ещё" in callback.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_admin_unlink_does_not_require_bot_removed(
    session_factory,
    make_client,
    make_channel,
    make_membership,
    monkeypatch,
):
    owner_id = 990151
    admin_id = 990152
    async with session_factory() as session:
        owner_client_id = await make_client(
            session,
            tg_user_id=owner_id,
            tg_chat_id=owner_id,
        )
        channel = await make_channel(
            session,
            owner_client_id=owner_client_id,
            tg_user_id=owner_id,
            tg_channel_id=-100990001051,
            title="Admin channel",
            username="@admin_channel",
        )
        admin_client_id = await make_client(
            session,
            tg_user_id=admin_id,
            tg_chat_id=admin_id,
        )
        await make_membership(
            session,
            channel.id,
            admin_client_id,
            role="admin",
        )
        await repos.set_active_channel(session, admin_client_id, channel.id)
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(
        handlers_connect,
        "session_factory",
        session_factory,
    )
    callback = _callback(f"channel:unlink:{channel_id}", admin_id)
    state = AsyncMock()
    bot = SimpleNamespace(
        id=999,
        get_chat_member=AsyncMock(),
    )

    await handlers_connect.channel_unlink(callback, state, bot)

    state.set_state.assert_awaited_once_with(UnlinkStates.waiting_confirmation)
    bot.get_chat_member.assert_not_awaited()


@pytest.mark.asyncio
async def test_channel_card_unlink_starts_confirmation(
    session_factory,
    make_client,
    make_channel,
    monkeypatch,
):
    tg_user_id = 990131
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
            tg_channel_id=-100990001031,
            title="Test channel",
            username="@test_channel",
        )
        await repos.set_active_channel(session, client_id, channel.id)
        await session.commit()
        channel_id = channel.id

    monkeypatch.setattr(
        handlers_connect,
        "session_factory",
        session_factory,
    )
    callback = _callback(f"channel:unlink:{channel_id}", tg_user_id)
    state = AsyncMock()
    bot = SimpleNamespace(
        id=999,
        get_chat_member=AsyncMock(
            return_value=SimpleNamespace(status=ChatMemberStatus.LEFT)
        ),
    )

    await handlers_connect.channel_unlink(callback, state, bot)

    state.set_state.assert_awaited_once_with(
        UnlinkStates.waiting_confirmation
    )
    state.update_data.assert_awaited_once()
    assert state.update_data.await_args.kwargs["unlink_channel_id"] == (
        channel_id
    )
    prompt = callback.message.answer.await_args.args[0]
    assert "@test_channel" in prompt
    back = callback.message.answer.await_args.kwargs["reply_markup"]
    assert f"channel:view:{channel_id}" in _callbacks(back)

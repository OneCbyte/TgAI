from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.enums import ChatMemberStatus
from sqlalchemy import select

from bot import handlers_connect, handlers_settings
from db import models as m
from db import repos


class _FakeState:
    def __init__(self, data=None):
        self.data = data or {}
        self.state = None

    async def get_data(self):
        return dict(self.data)

    async def update_data(self, **kwargs):
        self.data.update(kwargs)

    async def set_state(self, state):
        self.state = state

    async def clear(self):
        self.data = {}
        self.state = None


class _FakeBot:
    def __init__(self, chat):
        self.id = 42
        self.chat = chat
        self.get_chat = AsyncMock(return_value=chat)

    async def get_chat_member(self, _chat_id, user_id):
        if user_id == self.id:
            return SimpleNamespace(
                status=ChatMemberStatus.ADMINISTRATOR,
                can_post_messages=True,
            )
        return SimpleNamespace(status=ChatMemberStatus.ADMINISTRATOR)


@pytest.mark.asyncio
async def test_connect_rejects_user_without_channel_admin_rights():
    bot_id = 42
    chat_id = -100777000001
    chat = SimpleNamespace(
        id=chat_id,
        type="channel",
        title="Protected channel",
        username="protected_channel",
    )

    async def get_chat_member(_chat_id, user_id):
        if user_id == bot_id:
            return SimpleNamespace(
                status=ChatMemberStatus.ADMINISTRATOR,
                can_post_messages=True,
            )
        return SimpleNamespace(status=ChatMemberStatus.MEMBER)

    bot = SimpleNamespace(
        id=bot_id,
        get_chat=AsyncMock(return_value=chat),
        get_chat_member=AsyncMock(side_effect=get_chat_member),
    )
    message = SimpleNamespace(
        text="@protected_channel",
        from_user=SimpleNamespace(id=777, username="stranger", first_name="S"),
        chat=SimpleNamespace(id=777),
        answer=AsyncMock(),
    )
    state = AsyncMock()

    await handlers_connect.process_channel_username(message, state, bot)

    message.answer.assert_awaited()
    assert "владелец или администратор" in message.answer.await_args.args[0]
    state.get_data.assert_not_awaited()


@pytest.mark.asyncio
async def test_connect_schedules_job_for_verified_admin(
    session_factory,
    monkeypatch,
):
    chat = SimpleNamespace(
        id=-100777000002,
        type="channel",
        title="Verified channel",
        username="verified_channel",
    )
    bot = _FakeBot(chat)
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=778,
            tg_chat_id=778,
            username="verified",
            first_name="V",
        )
        await session.commit()

    state = AsyncMock()
    state.get_data = AsyncMock(return_value={"client_id": client_id})
    message = SimpleNamespace(
        text="@verified_channel",
        from_user=SimpleNamespace(id=778, username="verified", first_name="V"),
        chat=SimpleNamespace(id=778),
        answer=AsyncMock(),
    )
    monkeypatch.setattr(handlers_connect, "session_factory", session_factory)

    await handlers_connect.process_channel_username(message, state, bot)

    async with session_factory() as session:
        channel = await repos.get_channel_by_tg_id(session, chat.id)
        assert channel is not None
        job = await session.scalar(
            select(m.Job).where(m.Job.channel_id == channel.id)
        )
        membership = await repos.get_membership(
            session,
            client_id,
            channel.id,
        )
    assert channel.created_by_client_id == client_id
    assert membership.role == "owner"
    assert job is not None
    assert job.status == "scheduled"
    assert job.next_run_at is not None
    assert any(
        call.kwargs.get("topics") == []
        for call in state.update_data.await_args_list
    )


@pytest.mark.asyncio
async def test_connect_completes_without_broad_topics(
    session_factory,
    monkeypatch,
):
    chat = SimpleNamespace(
        id=-100777000003,
        type="channel",
        title="Empty topics channel",
        username="empty_topics_channel",
    )
    bot = _FakeBot(chat)
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=779,
            tg_chat_id=779,
            username="empty_topics",
            first_name="E",
        )
        await session.commit()

    state = _FakeState({"client_id": client_id})
    message = SimpleNamespace(
        text="@empty_topics_channel",
        from_user=SimpleNamespace(
            id=779,
            username="empty_topics",
            first_name="E",
        ),
        chat=SimpleNamespace(id=779),
        answer=AsyncMock(),
    )
    monkeypatch.setattr(handlers_connect, "session_factory", session_factory)
    monkeypatch.setattr(handlers_settings, "session_factory", session_factory)

    await handlers_connect.process_channel_username(message, state, bot)

    async with session_factory() as session:
        channel = await repos.get_channel_by_tg_id(session, chat.id)
    assert channel is not None
    assert state.data["topics"] == []

    callback = SimpleNamespace(
        from_user=message.from_user,
        message=SimpleNamespace(
            chat=SimpleNamespace(id=779),
            edit_text=AsyncMock(),
            answer=AsyncMock(),
        ),
        answer=AsyncMock(),
    )
    await handlers_settings.finish_topic_selection(callback, state)

    async with session_factory() as session:
        codes = await repos.get_channel_topic_codes(session, channel.id)
    assert codes == []
    assert callback.answer.await_args.args[0] == (
        "Рубрики сохранены. Канал не будет получать посты: "
        "нет ни рубрик, ни активных кастомных тем."
    )

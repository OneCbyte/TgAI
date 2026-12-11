from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select

from bot import handlers_sources
from bot import keyboards_sources as kb
from bot import menu as menu_ui
from bot.states import SourceStates
from db import models as m
from db import repos
from parsers.telegram import TelegramChannelError


class FakeState:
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


class FakePreviewParser:
    def __init__(self, *, error: Exception | None = None):
        self.error = error
        self.closed = False

    async def preview_channel(self, *, limit=10):
        if self.error is not None:
            raise self.error
        return SimpleNamespace(
            tg_channel_id=123456,
            username="demo_channel",
            title="Demo channel",
            items=[
                SimpleNamespace(
                    title="Первый пост",
                    body="Первый пост и подробности",
                    published_at=datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc),
                )
            ],
        )

    async def close(self):
        self.closed = True


def _user(tg_user_id: int):
    return SimpleNamespace(
        id=tg_user_id,
        username="tester",
        first_name="Tester",
    )


def _message(text: str, tg_user_id: int):
    return SimpleNamespace(
        text=text,
        from_user=_user(tg_user_id),
        chat=SimpleNamespace(id=tg_user_id),
        answer=AsyncMock(),
    )


def _callback(data: str, tg_user_id: int):
    return SimpleNamespace(
        data=data,
        from_user=_user(tg_user_id),
        message=SimpleNamespace(
            chat=SimpleNamespace(id=tg_user_id),
            answer=AsyncMock(),
            edit_text=AsyncMock(),
            edit_reply_markup=AsyncMock(),
        ),
        answer=AsyncMock(),
    )


def _callbacks(keyboard) -> set[str]:
    return {
        button.callback_data
        for row in keyboard.inline_keyboard
        for button in row
        if button.callback_data
    }


async def _add_source(
    session_factory,
    monkeypatch,
    tg_user_id: int,
    preview_parser: FakePreviewParser,
) -> tuple[SimpleNamespace, FakeState, int]:
    async with session_factory() as session:
        channel = await repos.bind_channel(
            session,
            (
                await repos.upsert_client(
                    session,
                    tg_user_id=tg_user_id,
                    tg_chat_id=tg_user_id,
                )
            ),
            -100970100001,
        )
        await session.commit()
        channel_id = channel

    monkeypatch.setattr(
        handlers_sources,
        "session_factory",
        session_factory,
    )
    monkeypatch.setattr(
        handlers_sources,
        "build_telegram_preview_parser",
        lambda username: preview_parser,
    )
    state = FakeState()
    callback = _callback(kb.SOURCE_ADD, tg_user_id)
    await handlers_sources.add_source(callback, state)
    message = _message("@demo_channel", tg_user_id)
    await handlers_sources.receive_source_username(message, state)
    return message, state, channel_id


@pytest.mark.asyncio
async def test_add_source_preview_confirm_and_delete(
    session_factory,
    monkeypatch,
):
    preview = FakePreviewParser()
    message, state, channel_id = await _add_source(
        session_factory,
        monkeypatch,
        980001,
        preview,
    )
    assert state.state == SourceStates.confirming_add
    assert "Первый пост" in message.answer.await_args.args[0]
    assert preview.closed is True

    confirm = _callback(kb.SOURCE_ADD_CONFIRM, 980001)
    await handlers_sources.confirm_add_source(confirm, state)

    async with session_factory() as session:
        source = await session.scalar(
            select(m.Source).where(m.Source.code == "tg_123456")
        )
        assert source is not None
        telegram_source = await session.scalar(
            select(m.TelegramSource).where(
                m.TelegramSource.source_id == source.id
            )
        )
        subscription_count = await session.scalar(
            select(func.count(m.ChannelSource.id)).where(
                m.ChannelSource.channel_id == channel_id
            )
        )
        source_id = source.id
    assert telegram_source.username == "demo_channel"
    assert telegram_source.title == "Demo channel"
    assert subscription_count == 1
    assert "Demo channel" in confirm.message.edit_text.await_args.args[0]
    assert "Источник добавлен" in confirm.answer.await_args.args[0]

    delete = _callback(f"{kb.SOURCE_DELETE_PREFIX}{source_id}", 980001)
    await handlers_sources.delete_source(delete, state)
    assert state.state == SourceStates.confirming_delete
    assert "удалён полностью" in delete.message.edit_text.await_args.args[0]

    delete_confirm = _callback(
        f"{kb.SOURCE_DELETE_CONFIRM_PREFIX}{source_id}",
        980001,
    )
    await handlers_sources.confirm_delete_source(delete_confirm, state)

    async with session_factory() as session:
        assert await session.get(m.Source, source_id) is None
        assert await session.scalar(
            select(m.TelegramSource).where(
                m.TelegramSource.source_id == source_id
            )
        ) is None


@pytest.mark.asyncio
async def test_delete_warns_when_source_used_by_another_channel(
    session_factory,
    monkeypatch,
):
    async with session_factory() as session:
        owner = await repos.upsert_client(
            session,
            tg_user_id=980002,
            tg_chat_id=980002,
        )
        first_channel = await repos.bind_channel(
            session,
            owner,
            -100970100002,
        )
        second_channel = await repos.bind_channel(
            session,
            owner,
            -100970100003,
        )
        source_id = await repos.create_source(
            session,
            code="tg_used",
            display_name="Used",
            kind="telegram",
        )
        await repos.create_telegram_source(
            session,
            source_id=source_id,
            tg_channel_id=777,
            username="used",
            title="Used",
        )
        await repos.subscribe_channel_to_source(session, first_channel, source_id)
        await repos.subscribe_channel_to_source(session, second_channel, source_id)
        await session.commit()

    monkeypatch.setattr(
        handlers_sources,
        "session_factory",
        session_factory,
    )
    state = FakeState()
    delete = _callback(f"{kb.SOURCE_DELETE_PREFIX}{source_id}", 980002)
    await handlers_sources.delete_source(delete, state)
    assert "другими каналами" in delete.message.edit_text.await_args.args[0]

    confirm = _callback(
        f"{kb.SOURCE_DELETE_CONFIRM_PREFIX}{source_id}",
        980002,
    )
    await handlers_sources.confirm_delete_source(confirm, state)

    async with session_factory() as session:
        assert await session.get(m.Source, source_id) is not None
        remaining = await repos.count_source_channels(session, source_id)
    assert remaining == 1


@pytest.mark.asyncio
async def test_preview_error_is_reported_to_user(
    session_factory,
    monkeypatch,
):
    preview = FakePreviewParser(error=TelegramChannelError("канал приватный"))
    message, state, _channel_id = await _add_source(
        session_factory,
        monkeypatch,
        980003,
        preview,
    )

    assert state.state == SourceStates.waiting_username
    assert "канал приватный" in message.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_telegram_error_count_pauses_and_success_resets(
    session_factory,
):
    async with session_factory() as session:
        source_id = await repos.create_source(
            session,
            code="tg_status",
            display_name="Status source",
            kind="telegram",
        )
        await repos.create_telegram_source(
            session,
            source_id=source_id,
            tg_channel_id=888,
            username="status_source",
            title="Status source",
        )
        source = await session.get(m.Source, source_id)
        source.last_parsed_at = datetime(2026, 12, 11, 1, 0)
        await session.commit()

        results = [
            await repos.mark_telegram_source_error(session, source_id)
            for _ in range(5)
        ]
        await session.commit()

        ripe = await repos.get_ripe_sources(session)
        await repos.mark_telegram_source_success(session, source_id)
        source = await session.get(m.Source, source_id)
        source.last_parsed_at = datetime(2026, 12, 11, 1, 0)
        await session.commit()
        recovered = await repos.get_telegram_source(session, source_id)
        ripe_after = await repos.get_ripe_sources(session)

    assert results[0][1] == "error"
    assert results[-1] == (5, "paused")
    assert source_id not in {source.id for source in ripe}
    assert recovered.status == "active"
    assert recovered.error_count == 0
    assert source_id in {source.id for source in ripe_after}


@pytest.mark.asyncio
async def test_source_limit_blocks_add_button(
    session_factory,
    monkeypatch,
):
    async with session_factory() as session:
        owner = await repos.upsert_client(
            session,
            tg_user_id=980004,
            tg_chat_id=980004,
        )
        channel_id = await repos.bind_channel(
            session,
            owner,
            -100970100004,
        )
        for index in range(repos.CHANNEL_SOURCE_LIMIT):
            source_id = await repos.create_source(
                session,
                code=f"tg_limit_{index}",
                display_name=f"Source {index}",
                kind="telegram",
            )
            await repos.create_telegram_source(
                session,
                source_id=source_id,
                tg_channel_id=index + 1,
                username=f"source_{index}",
                title=f"Source {index}",
            )
            await repos.subscribe_channel_to_source(
                session,
                channel_id,
                source_id,
            )
        await session.commit()

    monkeypatch.setattr(
        handlers_sources,
        "session_factory",
        session_factory,
    )
    callback = _callback(menu_ui.MENU_SOURCES, 980004)
    state = FakeState()
    await handlers_sources.open_sources(callback, state)

    assert "Подключено: 5 из 5" in callback.message.edit_text.await_args.args[0]
    assert kb.SOURCE_ADD not in _callbacks(
        callback.message.edit_text.await_args.kwargs["reply_markup"]
    )

    add = _callback(kb.SOURCE_ADD, 980004)
    await handlers_sources.add_source(add, state)
    assert "Лимит источников" in add.answer.await_args.args[0]

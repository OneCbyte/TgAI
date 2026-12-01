from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramRetryAfter
from sqlalchemy import select

from db import models as m
from db import repos
from scripts import notify


@pytest.mark.asyncio
async def test_notification_recipients_skip_blocked_and_duplicates(
    session_factory,
    make_client,
):
    async with session_factory() as session:
        first = await make_client(
            session,
            tg_user_id=970001,
            tg_chat_id=970101,
        )
        await make_client(
            session,
            tg_user_id=970002,
            tg_chat_id=970101,
        )
        await make_client(
            session,
            tg_user_id=970003,
            tg_chat_id=970103,
        )
        blocked = await make_client(
            session,
            tg_user_id=970004,
            tg_chat_id=970104,
        )
        await session.execute(
            m.Client.__table__.update()
            .where(m.Client.id == blocked)
            .values(is_bot_blocked=1)
        )
        await session.commit()

    async with session_factory() as session:
        recipients, skipped = await repos.list_notification_recipients(
            session
        )
        await session.commit()

    assert recipients[0].id == first
    assert [client.tg_chat_id for client in recipients] == [970101, 970103]
    assert skipped == 1


@pytest.mark.asyncio
async def test_deliver_sends_to_all_and_logs_system_notice(
    session_factory,
    make_client,
):
    async with session_factory() as session:
        first = await make_client(
            session,
            tg_user_id=970011,
            tg_chat_id=970111,
        )
        blocked = await make_client(
            session,
            tg_user_id=970012,
            tg_chat_id=970112,
        )
        await make_client(
            session,
            tg_user_id=970013,
            tg_chat_id=970111,
        )
        await session.commit()

    forbidden = notify.TelegramForbiddenError(
        SimpleNamespace(),
        "Forbidden: bot was blocked by the user",
    )
    bot = SimpleNamespace(
        send_message=AsyncMock(side_effect=[SimpleNamespace(), forbidden])
    )

    stats = await notify.deliver(
        bot,
        session_factory,
        "Бот снова работает",
        "recovery",
        delay=0,
    )

    assert stats.total == 2
    assert stats.sent == 1
    assert stats.blocked == 1
    assert stats.failed == 0
    assert stats.skipped == 1
    assert bot.send_message.await_count == 2

    async with session_factory() as session:
        blocked_client = await session.get(m.Client, blocked)
        logs = list(
            await session.scalars(
                select(m.NotificationLog).order_by(m.NotificationLog.id)
            )
        )

    assert blocked_client.is_bot_blocked == 1
    assert len(logs) == 2
    assert {log.kind for log in logs} == {"system_notice"}
    payloads = {log.client_id: log.payload for log in logs}
    assert payloads[first]["status"] == "sent"
    assert payloads[blocked]["status"] == "blocked"
    assert payloads[first]["type"] == "recovery"
    assert payloads[first]["source"] == "cli"


@pytest.mark.asyncio
async def test_deliver_dry_run_does_not_send_or_log(
    session_factory,
    make_client,
):
    async with session_factory() as session:
        await make_client(
            session,
            tg_user_id=970021,
            tg_chat_id=970121,
        )
        await session.commit()

    bot = SimpleNamespace(send_message=AsyncMock())

    stats = await notify.deliver(
        bot,
        session_factory,
        "Проверка",
        "info",
        dry_run=True,
    )

    assert stats.total == 1
    assert stats.sent == 0
    bot.send_message.assert_not_awaited()

    async with session_factory() as session:
        logs = list(await session.scalars(select(m.NotificationLog)))
    assert logs == []


@pytest.mark.asyncio
async def test_send_retries_after_flood_wait():
    bot = SimpleNamespace(
        send_message=AsyncMock(
            side_effect=[
                TelegramRetryAfter(
                    SimpleNamespace(),
                    "Too Many Requests",
                    1,
                ),
                SimpleNamespace(),
            ]
        )
    )
    sleep = AsyncMock()

    outcome = await notify._send_with_retry(
        bot,
        123,
        "text",
        sleep=sleep,
    )

    assert outcome == "sent"
    sleep.assert_awaited_once_with(1.5)
    assert bot.send_message.await_count == 2


@pytest.mark.asyncio
async def test_send_marks_chat_not_found_as_blocked():
    chat_not_found = notify.TelegramBadRequest(
        SimpleNamespace(),
        "Bad Request: chat not found",
    )
    bot = SimpleNamespace(
        send_message=AsyncMock(side_effect=chat_not_found)
    )

    outcome = await notify._send_with_retry(bot, 123, "text")

    assert outcome == "blocked"

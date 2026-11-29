import pytest

from bot.startup import STARTUP_TEXT, notify_startup
from config import settings
from db import repos


@pytest.mark.asyncio
async def test_list_owner_chat_ids_returns_distinct_unblocked_owners(
    session_factory,
    make_client,
    make_channel,
    make_membership,
):
    async with session_factory() as session:
        owner_a = await make_client(session, tg_user_id=860001)
        await make_channel(
            session,
            owner_client_id=owner_a,
            tg_channel_id=-100860000001,
        )
        await make_channel(
            session,
            owner_client_id=owner_a,
            tg_channel_id=-100860000002,
        )

        owner_b = await make_client(session, tg_user_id=860002)
        channel_b = await make_channel(
            session,
            owner_client_id=owner_b,
            tg_channel_id=-100860000003,
        )

        admin = await make_client(session, tg_user_id=860003)
        await make_membership(session, channel_b.id, admin, role="admin")

        blocked = await make_client(session, tg_user_id=860004)
        await make_channel(
            session,
            owner_client_id=blocked,
            tg_channel_id=-100860000004,
        )
        await repos.mark_client_blocked(session, 860004)
        await session.commit()

        chat_ids = await repos.list_owner_chat_ids(session)

    assert chat_ids == [860001, 860002]


@pytest.mark.asyncio
async def test_notify_startup_sends_to_operator_and_owners(
    session_factory,
    make_client,
    make_channel,
    make_membership,
    mock_bot,
    monkeypatch,
):
    monkeypatch.setattr(settings, "operator_chat_id", 860010)

    async with session_factory() as session:
        owner = await make_client(session, tg_user_id=860011)
        channel = await make_channel(
            session,
            owner_client_id=owner,
            tg_channel_id=-100860000011,
        )
        second_owner = await make_client(session, tg_user_id=860012)
        await make_channel(
            session,
            owner_client_id=second_owner,
            tg_channel_id=-100860000012,
        )
        admin = await make_client(session, tg_user_id=860013)
        await make_membership(session, channel.id, admin, role="admin")
        await session.commit()

    await notify_startup(mock_bot, session_factory)

    sent_chat_ids = [call.args[0] for call in mock_bot.send_message.await_args_list]
    assert sent_chat_ids == [860010, 860011, 860012]
    assert all(
        call.args[1] == STARTUP_TEXT
        for call in mock_bot.send_message.await_args_list
    )


@pytest.mark.asyncio
async def test_notify_startup_dedupes_operator_owner(
    session_factory,
    make_client,
    make_channel,
    mock_bot,
    monkeypatch,
):
    monkeypatch.setattr(settings, "operator_chat_id", 860021)

    async with session_factory() as session:
        owner = await make_client(session, tg_user_id=860021)
        await make_channel(
            session,
            owner_client_id=owner,
            tg_channel_id=-100860000021,
        )
        await session.commit()

    await notify_startup(mock_bot, session_factory)

    mock_bot.send_message.assert_awaited_once_with(860021, STARTUP_TEXT)


@pytest.mark.asyncio
async def test_notify_startup_survives_owner_query_failure(
    session_factory,
    mock_bot,
    monkeypatch,
):
    monkeypatch.setattr(settings, "operator_chat_id", 860031)

    async def fail_owner_query(session):
        raise RuntimeError("database is down")

    monkeypatch.setattr(repos, "list_owner_chat_ids", fail_owner_query)

    await notify_startup(mock_bot, session_factory)

    mock_bot.send_message.assert_awaited_once_with(860031, STARTUP_TEXT)

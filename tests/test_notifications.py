import pytest
from sqlalchemy import update

from db import models as m
from db import repos


AUTHOR_CHAT = 990001
MEMBER_CHAT = 990002


async def _setup(session_factory, make_channel, make_client, *, notify):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=991001, tg_channel_id=-100991000001)
        # Owner is the author; mute its publication notifications to isolate the matrix.
        await repos.set_member_flags(
            session, channel.id, channel.created_by_client_id, notify_publications=0
        )
        await session.execute(
            update(m.Client)
            .where(m.Client.id == channel.created_by_client_id)
            .values(tg_chat_id=AUTHOR_CHAT)
        )
        member = await make_client(session, tg_user_id=991002, tg_chat_id=MEMBER_CHAT)
        await repos.add_member(session, channel.id, member, role="admin")
        await repos.set_member_flags(session, channel.id, member, notify_publications=notify)
        await session.commit()
        return channel.id, channel.created_by_client_id


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "include_author,notify,expect_author,expect_member",
    [
        (True, 1, True, True),
        (True, 0, True, False),
        (False, 1, False, True),
        (False, 0, False, False),
    ],
)
async def test_publication_notification_matrix(
    session_factory,
    make_channel,
    make_client,
    include_author,
    notify,
    expect_author,
    expect_member,
):
    channel_id, author_id = await _setup(
        session_factory, make_channel, make_client, notify=notify
    )
    async with session_factory() as session:
        chats = await repos.list_publication_notification_chats(
            session,
            channel_id,
            author_client_id=author_id,
            include_author=include_author,
        )
        await session.commit()

    expected = []
    if expect_author:
        expected.append(AUTHOR_CHAT)
    if expect_member:
        expected.append(MEMBER_CHAT)
    assert chats == expected


@pytest.mark.asyncio
async def test_author_and_members_deduplicated(session_factory, make_channel, make_client):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=991011, tg_channel_id=-100991000011)
        # author also has notify_publications=1 -> must appear once, not twice
        await session.execute(
            update(m.Client)
            .where(m.Client.id == channel.created_by_client_id)
            .values(tg_chat_id=AUTHOR_CHAT)
        )
        member = await make_client(session, tg_user_id=991012, tg_chat_id=MEMBER_CHAT)
        await repos.add_member(session, channel.id, member, role="admin")
        await repos.set_member_flags(session, channel.id, member, notify_publications=1)
        await session.commit()
        channel_id = channel.id
        author_id = channel.created_by_client_id

    async with session_factory() as session:
        chats = await repos.list_publication_notification_chats(
            session,
            channel_id,
            author_client_id=author_id,
            include_author=True,
        )
        await session.commit()

    assert chats == [AUTHOR_CHAT, MEMBER_CHAT]


@pytest.mark.asyncio
async def test_decided_by_does_not_change_recipients(
    session_factory, make_channel, make_client
):
    channel_id, author_id = await _setup(
        session_factory, make_channel, make_client, notify=0
    )
    async with session_factory() as session:
        chats = await repos.list_publication_notification_chats(
            session,
            channel_id,
            author_client_id=author_id,
            include_author=True,
        )
        await session.commit()

    # Current matrix: manual author always + members with notify_publications=1.
    assert chats == [AUTHOR_CHAT]

from datetime import timedelta

import pytest
from sqlalchemy import select, update

from db import models as m
from db import repos
from db.session import utcnow


@pytest.mark.asyncio
async def test_consume_invite_does_not_demote_owner(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=850003, tg_channel_id=-100850000003
        )
        owner_id = channel.created_by_client_id
        token = await repos.create_invite(session, channel.id, owner_id)
        await session.commit()

        channel_id = await repos.consume_invite(session, token, owner_id)
        await session.commit()

        membership = await repos.get_membership(session, owner_id, channel_id)
    assert membership.role == "owner"


@pytest.mark.asyncio
async def test_consume_invite_creates_admin_membership(
    session_factory, make_channel, make_client
):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=850001, tg_channel_id=-100850000001)
        invitee = await make_client(session, tg_user_id=850002, tg_chat_id=850002)
        token = await repos.create_invite(session, channel.id, channel.created_by_client_id)
        await session.commit()

        channel_id = await repos.consume_invite(session, token, invitee)
        await session.commit()

        membership = await repos.get_membership(session, invitee, channel_id)
        assert channel_id == channel.id
        assert membership.role == "admin"


@pytest.mark.asyncio
async def test_consume_invite_twice_raises(session_factory, make_channel, make_client):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=850011, tg_channel_id=-100850000011)
        invitee = await make_client(session, tg_user_id=850012, tg_chat_id=850012)
        token = await repos.create_invite(session, channel.id, channel.created_by_client_id)
        await session.commit()

        await repos.consume_invite(session, token, invitee)
        await session.commit()

        with pytest.raises(repos.InviteInvalid):
            await repos.consume_invite(session, token, invitee)


@pytest.mark.asyncio
async def test_consume_invite_expired_raises(session_factory, make_channel, make_client):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=850021, tg_channel_id=-100850000021)
        invitee = await make_client(session, tg_user_id=850022, tg_chat_id=850022)
        token = await repos.create_invite(session, channel.id, channel.created_by_client_id)
        await session.commit()

        await session.execute(
            update(m.ChannelInvite)
            .where(m.ChannelInvite.token == token)
            .values(expires_at=utcnow() - timedelta(seconds=1))
        )
        await session.commit()

        with pytest.raises(repos.InviteInvalid):
            await repos.consume_invite(session, token, invitee)


@pytest.mark.asyncio
async def test_consume_invite_revoked_raises(session_factory, make_channel, make_client):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=850031, tg_channel_id=-100850000031)
        invitee = await make_client(session, tg_user_id=850032, tg_chat_id=850032)
        token = await repos.create_invite(session, channel.id, channel.created_by_client_id)
        await session.commit()

        await repos.revoke_invites(session, channel.id)
        await session.commit()

        with pytest.raises(repos.InviteInvalid):
            await repos.consume_invite(session, token, invitee)


@pytest.mark.asyncio
async def test_consume_invite_atomic_used_count(session_factory, make_channel, make_client):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=850041, tg_channel_id=-100850000041)
        invitee = await make_client(session, tg_user_id=850042, tg_chat_id=850042)
        token = await repos.create_invite(session, channel.id, channel.created_by_client_id, max_uses=3)
        await session.commit()

        await repos.consume_invite(session, token, invitee)
        await session.commit()

        invite = await session.scalar(
            select(m.ChannelInvite).where(m.ChannelInvite.token == token)
        )
        assert invite.used_count == 1
        assert invite.max_uses == 3

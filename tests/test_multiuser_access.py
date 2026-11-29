import pytest
from sqlalchemy import func, select

from db import models as m
from db import repos


@pytest.mark.asyncio
async def test_channel_member_unique(session_factory, make_channel, make_client):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=840001, tg_channel_id=-100840000001)
        other = await make_client(session, tg_user_id=840002, tg_chat_id=840002)
        await session.commit()

        await repos.add_member(session, channel.id, other, role="admin")
        await session.commit()

        # Adding the same pair again must not create a second row.
        await repos.add_member(session, channel.id, other, role="admin")
        await session.commit()

        count = await session.scalar(
            select(func.count(m.ChannelMember.id)).where(
                m.ChannelMember.channel_id == channel.id,
                m.ChannelMember.client_id == other,
            )
        )
        assert count == 1


@pytest.mark.asyncio
async def test_add_owner_member_idempotent(session_factory, make_channel, make_client):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=840011, tg_channel_id=-100840000011)
        client_id = await make_client(session, tg_user_id=840012, tg_chat_id=840012)
        await session.commit()

        await repos.add_member(session, channel.id, client_id, role="owner")
        await session.commit()
        await repos.add_member(session, channel.id, client_id, role="owner")
        await session.commit()

        membership = await repos.get_membership(session, client_id, channel.id)
        assert membership.role == "owner"


@pytest.mark.asyncio
async def test_require_role_matrix(session_factory, make_channel, make_client):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=840021, tg_channel_id=-100840000021)
        owner_id = channel.client_id
        admin_id = await make_client(session, tg_user_id=840022, tg_chat_id=840022)
        stranger_id = await make_client(session, tg_user_id=840023, tg_chat_id=840023)
        await repos.add_member(session, channel.id, admin_id, role="admin")
        await session.commit()

        # non-member -> AccessDenied
        with pytest.raises(repos.AccessDenied):
            await repos.require_role(session, stranger_id, channel.id)

        # admin allowed for default (owner, admin)
        membership = await repos.require_role(session, admin_id, channel.id)
        assert membership.role == "admin"

        # owner allowed
        membership = await repos.require_role(session, owner_id, channel.id)
        assert membership.role == "owner"

        # admin NOT allowed for owner-only
        with pytest.raises(repos.AccessDenied):
            await repos.require_role(session, admin_id, channel.id, roles=("owner",))


@pytest.mark.asyncio
async def test_list_client_channels_via_membership(
    session_factory, make_channel, make_client
):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=840031, tg_channel_id=-100840000031)
        member_id = await make_client(session, tg_user_id=840032, tg_chat_id=840032)
        await repos.add_member(session, channel.id, member_id, role="admin")
        await session.commit()

        entries = await repos.list_client_channels(session, member_id)
        assert len(entries) == 1
        assert entries[0]["channel"].id == channel.id
        assert entries[0]["role"] == "admin"


@pytest.mark.asyncio
async def test_resolve_active_channel_deterministic_order_by_id(
    session_factory, make_channel
):
    async with session_factory() as session:
        first = await make_channel(session, tg_user_id=840041, tg_channel_id=-100840000041)
        second = await make_channel(
            session,
            owner_client_id=first.client_id,
            tg_channel_id=-100840000042,
        )
        await session.commit()
        client_id = first.client_id

        resolved = await repos.resolve_active_channel(session, client_id)
        assert resolved.id == first.id
        assert first.id < second.id


@pytest.mark.asyncio
async def test_resolve_active_channel_nulls_when_no_membership(session_factory, make_client):
    async with session_factory() as session:
        client_id = await make_client(session, tg_user_id=840051, tg_chat_id=840051)
        await session.commit()

        resolved = await repos.resolve_active_channel(session, client_id)
        assert resolved is None

        pref = await session.get(m.ClientPreference, client_id)
        assert pref is None or pref.active_channel_id is None

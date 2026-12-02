import pytest
from sqlalchemy import select, update

from db import models as m
from db import repos
from db.session import utcnow


@pytest.mark.asyncio
async def test_bind_channel_reactivates_paused_channel(session_factory, make_channel):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=930001, tg_channel_id=-100930000001
        )
        await session.execute(
            update(m.Channel)
            .where(m.Channel.id == channel.id)
            .values(status="paused_no_rights")
        )
        await session.commit()
        channel_id = channel.id
        client_id = channel.created_by_client_id

    async with session_factory() as session:
        returned_id = await repos.bind_channel(session, client_id, -100930000001)
        await session.commit()
        status = await session.scalar(
            select(m.Channel.status).where(m.Channel.id == channel_id)
        )

    assert returned_id == channel_id
    assert status == "active"


@pytest.mark.asyncio
async def test_set_job_status_upserts_when_missing(session_factory, make_channel):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=930002, tg_channel_id=-100930000002
        )
        await session.commit()
        channel_id = channel.id

    async with session_factory() as session:
        await repos.set_job_status(session, channel_id, status="paused")
        await session.commit()
        job = await session.scalar(
            select(m.Job).where(m.Job.channel_id == channel_id)
        )

    assert job is not None
    assert job.status == "paused"


@pytest.mark.asyncio
async def test_set_job_status_sets_next_run_at(session_factory, make_channel):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=930004, tg_channel_id=-100930000004
        )
        await session.commit()
        channel_id = channel.id

    scheduled_for = utcnow().replace(microsecond=0)
    async with session_factory() as session:
        await repos.set_job_status(
            session,
            channel_id,
            status="scheduled",
            next_run_at=scheduled_for,
        )
        await session.commit()
        job = await session.scalar(
            select(m.Job).where(m.Job.channel_id == channel_id)
        )

    assert job is not None
    assert job.status == "scheduled"
    assert job.next_run_at == scheduled_for


@pytest.mark.asyncio
async def test_backfill_jobs_creates_for_active_channels(session_factory, make_channel):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=930003, tg_channel_id=-100930000003
        )
        await session.commit()
        channel_id = channel.id

    async with session_factory() as session:
        count = await repos.backfill_jobs(session)
        await session.commit()
        job = await session.scalar(
            select(m.Job).where(m.Job.channel_id == channel_id)
        )

    assert count == 1
    assert job is not None
    assert job.status == "scheduled"

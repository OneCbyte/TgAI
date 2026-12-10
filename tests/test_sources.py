import uuid

import pytest
from sqlalchemy import delete, func, select

from db import models as m
from db.repos import (
    SourceLimitExceeded,
    create_telegram_source,
    get_source_by_code,
    get_source_by_id,
    subscribe_channel_to_source,
    unsubscribe_channel_from_source,
)
from scripts.seed_data import seed_sources


@pytest.mark.asyncio
async def test_seed_sources_sets_site_kind_and_poll_interval(
    session_factory,
) -> None:
    async with session_factory() as session:
        lenta = await get_source_by_code(session, "lenta")
        rbc = await get_source_by_code(session, "rbc")

        assert lenta is not None
        assert rbc is not None
        assert lenta.kind == "site"
        assert rbc.kind == "site"
        assert lenta.poll_interval_sec == 120
        assert rbc.poll_interval_sec == 120
        assert await get_source_by_id(session, lenta.id) is lenta


@pytest.mark.asyncio
async def test_seed_sources_upserts_existing_rows(session_factory) -> None:
    async with session_factory() as session:
        lenta = await get_source_by_code(session, "lenta")
        assert lenta is not None
        lenta.kind = "telegram"
        lenta.poll_interval_sec = 999
        await session.commit()

        await seed_sources(session)
        await session.commit()
        session.expire_all()

        refreshed = await get_source_by_code(session, "lenta")
        assert refreshed is not None
        assert refreshed.kind == "site"
        assert refreshed.poll_interval_sec == 120
        count = await session.scalar(
            select(func.count(m.Source.id)).where(m.Source.code == "lenta")
        )
        assert count == 1


@pytest.mark.asyncio
async def test_channel_source_limit_and_unsubscribe(
    session_factory,
    make_channel,
) -> None:
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=701001,
            tg_channel_id=-100701000001,
            username="source_limit_channel",
        )
        source_ids = []
        for index in range(6):
            source = m.Source(
                code=f"tg_test_{uuid.uuid4().hex[:12]}",
                display_name=f"Test Telegram {index}",
                kind="telegram",
                poll_interval_sec=300,
                is_enabled=1,
            )
            session.add(source)
            await session.flush()
            source_ids.append(source.id)

        telegram_source_id = await create_telegram_source(
            session,
            source_id=source_ids[0],
            tg_channel_id=-100701000001,
            username="source_limit_channel",
            title="Source limit channel",
        )
        assert telegram_source_id is not None

        first_subscription_id = None
        for source_id in source_ids[:5]:
            subscription_id = await subscribe_channel_to_source(
                session,
                channel.id,
                source_id,
            )
            if first_subscription_id is None:
                first_subscription_id = subscription_id

        duplicate_id = await subscribe_channel_to_source(
            session,
            channel.id,
            source_ids[0],
        )
        assert duplicate_id == first_subscription_id
        count = await session.scalar(
            select(func.count(m.ChannelSource.id)).where(
                m.ChannelSource.channel_id == channel.id
            )
        )
        assert count == 5

        with pytest.raises(SourceLimitExceeded):
            await subscribe_channel_to_source(
                session,
                channel.id,
                source_ids[5],
            )

        assert await unsubscribe_channel_from_source(
            session,
            channel.id,
            source_ids[4],
        )
        await subscribe_channel_to_source(
            session,
            channel.id,
            source_ids[5],
        )
        await session.commit()

        count = await session.scalar(
            select(func.count(m.ChannelSource.id)).where(
                m.ChannelSource.channel_id == channel.id
            )
        )
        assert count == 5

        await session.execute(
            delete(m.ChannelSource).where(
                m.ChannelSource.channel_id == channel.id
            )
        )
        await session.execute(
            delete(m.TelegramSource).where(
                m.TelegramSource.source_id.in_(source_ids)
            )
        )
        await session.execute(
            delete(m.Channel).where(m.Channel.id == channel.id)
        )
        await session.execute(
            delete(m.Source).where(m.Source.id.in_(source_ids))
        )
        await session.commit()

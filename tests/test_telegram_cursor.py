import pytest
from sqlalchemy import func, select

from db import models as m
from db import repos


@pytest.mark.asyncio
async def test_new_subscriber_does_not_reset_telegram_cursor(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        first_channel = await make_channel(
            session,
            tg_user_id=981001,
            tg_channel_id=-100981000001,
        )
        second_channel = await make_channel(
            session,
            tg_user_id=981002,
            tg_channel_id=-100981000002,
        )
        source_id = await repos.create_source(
            session,
            code="tg_cursor",
            display_name="Cursor source",
            kind="telegram",
        )
        await repos.create_telegram_source(
            session,
            source_id=source_id,
            tg_channel_id=123456,
            username="cursor_channel",
            title="Cursor source",
            last_message_id=42,
        )
        await repos.subscribe_channel_to_source(
            session,
            first_channel.id,
            source_id,
        )
        await session.commit()

        first = await repos.get_telegram_source(session, source_id)
        assert first.last_message_id == 42

        await repos.subscribe_channel_to_source(
            session,
            second_channel.id,
            source_id,
        )
        await session.commit()

        second = await repos.get_telegram_source(session, source_id)
        subscription_count = await session.scalar(
            select(func.count(m.ChannelSource.id)).where(
                m.ChannelSource.source_id == source_id
            )
        )

    assert second.last_message_id == 42
    assert subscription_count == 2

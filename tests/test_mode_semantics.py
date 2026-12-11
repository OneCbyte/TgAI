from pathlib import Path

import pytest
from sqlalchemy import select

from db import models as m
from db import repos


ROOT = Path(__file__).resolve().parent.parent
NON_PUBLICATION_FILES = (
    "worker/main.py",
    "split/grouping.py",
    "routing/service.py",
    "worker/cleanup.py",
)
FORBIDDEN_MODE_READS = (
    "ChannelSetting.mode",
    "channel_settings.mode",
    "settings.mode",
)


def test_collection_grouping_and_routing_do_not_read_channel_mode():
    for relative_path in NON_PUBLICATION_FILES:
        source = (ROOT / relative_path).read_text(encoding="utf-8")
        for marker in FORBIDDEN_MODE_READS:
            assert marker not in source, (relative_path, marker)


@pytest.mark.asyncio
async def test_group_selection_does_not_depend_on_publication_mode(
    session_factory,
    make_channel,
    make_grouped_news,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=995101,
            tg_channel_id=-100995100101,
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        group = await make_grouped_news(
            session,
            title="Group selection is mode-independent",
        )
        source_id = await session.scalar(
            select(m.Source.id).where(m.Source.code == "lenta")
        )
        assert source_id is not None
        await repos.insert_grouped_news_source_data(
            session,
            grouped_news_id=group.id,
            news_item_id=None,
            source_id=source_id,
            source_name="Lenta.ru",
            title="Source title",
            body="Source body",
            url="https://example.test/mode-selection",
            published_at=None,
            position=0,
        )
        await session.commit()
        channel_id = channel.id

        manual = await repos.pick_fresh_grouped_news_batch(
            session,
            channel_id,
            limit=1,
        )
        await repos.save_settings(session, channel_id, mode="auto")
        await session.commit()
        auto = await repos.pick_fresh_grouped_news_batch(
            session,
            channel_id,
            limit=1,
        )

    assert [item.id for item in manual] == [item.id for item in auto]

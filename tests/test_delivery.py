import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update
from unittest.mock import AsyncMock

from db import models as m
from db import repos
from db.session import utcnow
from worker.generation import generate_for_channel


async def _lenta_id(session) -> int:
    source_id = await session.scalar(
        select(m.Source.id).where(m.Source.code == "lenta")
    )
    assert source_id is not None
    return source_id


async def _attach_source(
    session,
    group_id: int,
    source_id: int,
    *,
    title: str,
    url: str,
    position: int,
) -> None:
    await repos.insert_grouped_news_source_data(
        session,
        grouped_news_id=group_id,
        news_item_id=None,
        source_id=source_id,
        source_name=title,
        title=title,
        body=f"Body for {title}",
        url=url,
        published_at=None,
        position=position,
    )


@pytest.mark.asyncio
async def test_foreign_telegram_source_is_invisible_until_subscribed(
    session_factory,
    make_channel,
    make_grouped_news,
):
    code = f"tg_delivery_{uuid.uuid4().hex[:10]}"
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=970001,
            tg_channel_id=-100970000001,
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        source = m.Source(
            code=code,
            kind="telegram",
            is_enabled=1,
            poll_interval_sec=120,
        )
        session.add(source)
        await session.flush()
        group = await make_grouped_news(session, title="Foreign event")
        await _attach_source(
            session,
            group.id,
            source.id,
            title="Foreign channel",
            url="https://t.me/foreign/1",
            position=0,
        )
        await session.commit()
        channel_id = channel.id
        group_id = group.id
        source_id = source.id

    async with session_factory() as session:
        assert await repos.pick_fresh_grouped_news(session, channel_id) is None
        await repos.subscribe_channel_to_source(
            session,
            channel_id,
            source_id,
        )
        await session.commit()
        assert (
            await repos.pick_fresh_grouped_news(session, channel_id)
        ).id == group_id


@pytest.mark.asyncio
async def test_custom_topic_only_event_is_delivered(
    session_factory,
    make_channel,
    make_grouped_news,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=970002,
            tg_channel_id=-100970000002,
        )
        await repos.set_channel_topics(session, channel.id, ["economics"])
        topic_id = await repos.create_custom_topic(
            session,
            channel_id=channel.id,
            created_by_client_id=channel.created_by_client_id,
            name="Ставка",
            description="События о ключевой ставке",
            scope_mode="all",
            include_keywords=["ставка"],
            strictness="norm",
            status="active",
        )
        group = await make_grouped_news(
            session,
            title="ЦБ повысил ключевую ставку",
        )
        await _attach_source(
            session,
            group.id,
            await _lenta_id(session),
            title="Lenta.ru",
            url="https://example.test/custom",
            position=0,
        )
        await repos.upsert_grouped_news_custom_topics(
            session,
            [
                {
                    "grouped_news_id": group.id,
                    "custom_topic_id": topic_id,
                    "relevance": "exact",
                    "confidence": "high",
                    "reason": "Совпадение",
                    "matcher": "llm",
                    "topic_version": 1,
                    "matcher_version": "llm_v1",
                    "decided_at": None,
                }
            ],
        )
        await session.commit()
        channel_id = channel.id
        group_id = group.id

    async with session_factory() as session:
        picked = await repos.pick_fresh_grouped_news(session, channel_id)
        waiting = await repos.count_fresh_grouped_news_for_channel(
            session,
            channel_id,
        )

    assert picked is not None
    assert picked.id == group_id
    assert waiting == 1


@pytest.mark.asyncio
async def test_custom_topic_only_event_is_delivered_without_broad_topics(
    session_factory,
    make_channel,
    make_grouped_news,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=970012,
            tg_channel_id=-100970000012,
        )
        topic_id = await repos.create_custom_topic(
            session,
            channel_id=channel.id,
            created_by_client_id=channel.created_by_client_id,
            name="Ставка",
            description="События о ключевой ставке",
            scope_mode="all",
            include_keywords=["ставка"],
            strictness="norm",
            status="active",
        )
        group = await make_grouped_news(
            session,
            title="ЦБ повысил ключевую ставку",
        )
        await _attach_source(
            session,
            group.id,
            await _lenta_id(session),
            title="Lenta.ru",
            url="https://example.test/custom-only",
            position=0,
        )
        await repos.upsert_grouped_news_custom_topics(
            session,
            [
                {
                    "grouped_news_id": group.id,
                    "custom_topic_id": topic_id,
                    "relevance": "exact",
                    "confidence": "high",
                    "reason": "Совпадение",
                    "matcher": "llm",
                    "topic_version": 1,
                    "matcher_version": "llm_v1",
                    "decided_at": None,
                }
            ],
        )
        await session.commit()
        channel_id = channel.id
        group_id = group.id

    async with session_factory() as session:
        assert await repos.get_channel_topic_codes(session, channel_id) == []
        picked = await repos.pick_fresh_grouped_news(session, channel_id)
        waiting = await repos.count_fresh_grouped_news_for_channel(
            session,
            channel_id,
        )

    assert picked is not None
    assert picked.id == group_id
    assert waiting == 1


@pytest.mark.asyncio
async def test_channel_without_topics_or_custom_topics_gets_nothing(
    session_factory,
    make_channel,
    make_grouped_news,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=970013,
            tg_channel_id=-100970000013,
        )
        group = await make_grouped_news(
            session,
            title="Обычная новость без темы канала",
        )
        await _attach_source(
            session,
            group.id,
            await _lenta_id(session),
            title="Lenta.ru",
            url="https://example.test/no-topics",
            position=0,
        )
        await session.commit()
        channel_id = channel.id

    async with session_factory() as session:
        picked = await repos.pick_fresh_grouped_news(session, channel_id)
        waiting = await repos.count_fresh_grouped_news_for_channel(
            session,
            channel_id,
        )

    assert picked is None
    assert waiting == 0


@pytest.mark.asyncio
async def test_generation_projects_sources_title_and_links(
    session_factory,
    make_channel,
    make_grouped_news,
    mock_bot,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=970003,
            tg_channel_id=-100970000003,
            mode="auto",
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        group = await make_grouped_news(
            session,
            title="Synthetic group title",
        )
        lenta_id = await _lenta_id(session)
        await _attach_source(
            session,
            group.id,
            lenta_id,
            title="Allowed source title",
            url="https://example.test/allowed",
            position=0,
        )
        foreign = m.Source(
            code=f"tg_projection_{uuid.uuid4().hex[:10]}",
            kind="telegram",
            is_enabled=1,
            poll_interval_sec=120,
        )
        session.add(foreign)
        await session.flush()
        await _attach_source(
            session,
            group.id,
            foreign.id,
            title="Foreign source title",
            url="https://t.me/foreign/projection",
            position=1,
        )
        await session.commit()
        channel_id = channel.id

    llm = AsyncMock()
    llm.chat = AsyncMock(return_value="generated post")
    redis = AsyncMock()
    redis.enqueue_job = AsyncMock(return_value=None)
    info = {
        "channel_id": channel_id,
        "generate_interval_sec": 900,
        "generate_batch_size": 1,
        "drafts_limit": 10,
        "mode": "auto",
        "show_source_links": 1,
    }
    ctx = {
        "session_factory": session_factory,
        "bot": mock_bot,
        "llm": llm,
        "redis": redis,
    }
    await generate_for_channel(ctx, info)

    user_content = llm.chat.await_args.args[0][1]["content"]
    assert "Allowed source title" in user_content
    assert "Body for Allowed source title" in user_content
    assert "Synthetic group title" not in user_content
    assert "Foreign source title" not in user_content

    draft_id = redis.enqueue_job.await_args.args[1]
    async with session_factory() as session:
        draft = await repos.get_draft(session, draft_id)
        consumption = await session.scalar(
            select(m.ConsumptionJournal).where(
                m.ConsumptionJournal.channel_id == channel_id
            )
        )
        pending = await repos.count_pending_drafts(session, channel_id)
        draft_count = await session.scalar(
            select(func.count(m.Draft.id)).where(
                m.Draft.channel_id == channel_id
            )
        )

    assert draft is not None
    assert draft.source_links == [
        {"source_name": "Allowed source title", "url": "https://example.test/allowed"}
    ]
    assert draft.generation_meta["source_count"] == 1
    assert consumption is not None
    assert consumption.kind == "auto"
    assert pending == 0
    assert draft_count == 1

    await generate_for_channel(ctx, info)
    async with session_factory() as session:
        draft_count = await session.scalar(
            select(func.count(m.Draft.id)).where(
                m.Draft.channel_id == channel_id
            )
        )
    assert draft_count == 1
    assert llm.chat.await_count == 1


@pytest.mark.asyncio
async def test_cleanup_removes_old_consumption_journal(
    session_factory,
    make_channel,
    make_grouped_news,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=970004,
            tg_channel_id=-100970000004,
        )
        group = await make_grouped_news(session, title="Journal cleanup")
        await repos.mark_group_consumed(
            session,
            channel.id,
            group.id,
            kind="draft",
        )
        await session.execute(
            update(m.ConsumptionJournal)
            .where(m.ConsumptionJournal.channel_id == channel.id)
            .values(consumed_at=utcnow() - timedelta(days=31))
        )
        await session.commit()

    from worker.main import cleanup_ttl

    await cleanup_ttl({"session_factory": session_factory})
    async with session_factory() as session:
        count = await session.scalar(
            select(func.count(m.ConsumptionJournal.id))
        )
    assert count == 0

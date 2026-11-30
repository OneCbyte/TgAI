from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from contracts.news import NewsItem, NewsSource
from db import models as m
from db import repos
from db.session import utcnow


@pytest.mark.asyncio
async def test_upsert_client_idempotent(session_factory):
    async with session_factory() as session:
        first = await repos.upsert_client(
            session, tg_user_id=810001, tg_chat_id=810001, username="u1"
        )
        await session.commit()
        second = await repos.upsert_client(
            session, tg_user_id=810001, tg_chat_id=810002, username="u2"
        )
        await session.commit()

        count = await session.scalar(
            select(func.count(m.Client.id)).where(m.Client.tg_user_id == 810001)
        )
        assert first == second
        assert count == 1


@pytest.mark.asyncio
async def test_news_dedup_by_source_external(session_factory):
    item = NewsItem(
        source_code=NewsSource.LENTA,
        external_id="dedup-1",
        topic_code="russia",
        title="Dedup",
        snippet="Short lead",
        body="Full article body",
        fetched_at=utcnow(),
    )
    async with session_factory() as session:
        first = await repos.upsert_news_item(session, item)
        await session.commit()
        second = await repos.upsert_news_item(session, item)
        await session.commit()

        count = await session.scalar(
            select(func.count(m.NewsItem.id)).where(m.NewsItem.external_id == "dedup-1")
        )
        stored_body = await session.scalar(
            select(m.NewsItem.body).where(m.NewsItem.external_id == "dedup-1")
        )
        stored_snippet = await session.scalar(
            select(m.NewsItem.snippet).where(m.NewsItem.external_id == "dedup-1")
        )
        assert first is True
        assert second is False
        assert count == 1
        assert stored_body == "Full article body"
        assert stored_snippet == "Short lead"


@pytest.mark.asyncio
async def test_default_drafts_limit_is_50(session_factory, make_client):
    async with session_factory() as session:
        client_id = await make_client(session, tg_user_id=810105)
        channel_id = await repos.bind_channel(
            session, client_id, -100810000105
        )
        await repos.save_settings(session, channel_id, mode="manual")
        await session.commit()
        settings = await repos.get_channel_settings(session, channel_id)
    assert settings.drafts_limit == 50
    assert settings.sleep_enabled == 0
    assert settings.show_source_links == 0


@pytest.mark.asyncio
async def test_pick_fresh_grouped_news_skips_used(session_factory, make_channel, make_grouped_news):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=810101, tg_channel_id=-100810000101)
        await repos.set_channel_topics(session, channel.id, ["russia"])
        used = await make_grouped_news(session)
        await session.commit()

        await repos.create_draft(session, channel.id, used.id, "used cluster")
        await session.commit()
        assert await repos.pick_fresh_grouped_news(session, channel.id) is None

        fresh = await make_grouped_news(session)
        await session.commit()
        picked = await repos.pick_fresh_grouped_news(session, channel.id)
        assert picked is not None
        assert picked.id == fresh.id


@pytest.mark.asyncio
async def test_has_active_topic_channels_respects_sleep(
    session_factory, make_channel
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=810201,
            tg_channel_id=-100810000201,
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        await session.commit()
        assert await repos.has_active_topic_channels(session, "russia") is True

        await repos.save_settings(session, channel.id, sleep_enabled=1)
        await session.commit()
        assert await repos.has_active_topic_channels(session, "russia") is False


@pytest.mark.asyncio
async def test_show_source_links_setting_persists(session_factory, make_channel):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=810202,
            tg_channel_id=-100810000202,
        )
        await repos.save_settings(session, channel.id, show_source_links=1)
        await session.commit()
        settings = await repos.get_channel_settings(session, channel.id)
    assert settings.show_source_links == 1


@pytest.mark.asyncio
async def test_create_draft_limit(session_factory, make_channel, make_grouped_news):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=810102, tg_channel_id=-100810000102, drafts_limit=2
        )
        c1 = await make_grouped_news(session)
        c2 = await make_grouped_news(session)
        c3 = await make_grouped_news(session)
        await session.commit()

        await repos.create_draft(session, channel.id, c1.id, "first")
        await repos.create_draft(session, channel.id, c2.id, "second")
        await session.commit()

        assert await repos.count_pending_drafts(session, channel.id) == 2
        with pytest.raises(repos.DraftLimitExceeded):
            await repos.create_draft(session, channel.id, c3.id, "third")


@pytest.mark.asyncio
async def test_publication_two_phase_posts_count(session_factory, make_channel, make_draft):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=810103, tg_channel_id=-100810000103)
        draft = await make_draft(session, channel.id)
        await session.commit()

        publication_id = await repos.create_publication_sending(
            session, draft.id, channel.id
        )
        await session.commit()
        initial = await session.scalar(
            select(m.Publication.status).where(m.Publication.id == publication_id)
        )
        assert initial == "sending"

        await repos.mark_publication_sent(session, publication_id, 90001)
        await session.commit()

        final_status = await session.scalar(
            select(m.Publication.status).where(m.Publication.id == publication_id)
        )
        posts_count = await session.scalar(
            select(m.Channel.posts_count).where(m.Channel.id == channel.id)
        )
        assert final_status == "sent"
        assert posts_count == 1


@pytest.mark.asyncio
async def test_expire_pending_keeps_rejected_and_published(
    session_factory, make_channel, make_draft
):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=810104, tg_channel_id=-100810000104)
        pending = await make_draft(session, channel.id, status="pending")
        rejected = await make_draft(session, channel.id, status="rejected")
        published = await make_draft(session, channel.id, status="published")
        await session.commit()

        await session.execute(
            update(m.Draft)
            .where(m.Draft.id.in_([pending.id, rejected.id, published.id]))
            .values(created_at=utcnow() - timedelta(hours=25))
        )
        await session.commit()

        expired = await repos.expire_pending_drafts(session)
        await session.commit()

        rows = await session.execute(
            select(m.Draft.id, m.Draft.status).where(
                m.Draft.id.in_([pending.id, rejected.id, published.id])
            )
        )
        statuses = dict(rows.all())

        assert expired == 1
        assert statuses[pending.id] == "expired"
        assert statuses[rejected.id] == "rejected"
        assert statuses[published.id] == "published"


@pytest.mark.asyncio
async def test_ttl_delete_news_and_grouped_news(session_factory, make_grouped_news):
    async with session_factory() as session:
        item = NewsItem(
            source_code=NewsSource.LENTA,
            external_id="ttl-news-1",
            topic_code="russia",
            title="TTL news",
            fetched_at=utcnow(),
        )
        await repos.upsert_news_item(session, item)
        await session.commit()
        await session.execute(
            update(m.NewsItem)
            .where(m.NewsItem.external_id == "ttl-news-1")
            .values(expires_at=utcnow() - timedelta(seconds=1))
        )
        await session.commit()
        assert await repos.delete_expired_news(session) == 1

        group = await make_grouped_news(session)
        await session.commit()
        await session.execute(
            update(m.GroupedNews)
            .where(m.GroupedNews.id == group.id)
            .values(expires_at=utcnow() - timedelta(seconds=1))
        )
        await session.commit()
        assert await repos.delete_expired_grouped_news(session) == 1

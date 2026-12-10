from datetime import timedelta

import pytest
from sqlalchemy import delete, func, select, update

from contracts.news import NewsItem, NewsSource
from db import models as m
from db import repos
from db.session import utcnow


async def _attach_lenta_source(session, grouped_news_id: int) -> None:
    source_id = await session.scalar(
        select(m.Source.id).where(m.Source.code == "lenta")
    )
    assert source_id is not None
    await repos.insert_grouped_news_source_data(
        session,
        grouped_news_id=grouped_news_id,
        news_item_id=None,
        source_id=source_id,
        source_name="Lenta.ru",
        title="Source",
        body="Body",
        url="https://example.test/source",
        published_at=None,
        position=0,
    )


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
async def test_upsert_client_clears_blocked_flag(session_factory):
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=810004,
            tg_chat_id=810004,
        )
        await repos.mark_client_blocked(session, 810004)
        await session.commit()
        assert await session.scalar(
            select(m.Client.is_bot_blocked).where(m.Client.id == client_id)
        ) == 1

        await repos.upsert_client(
            session,
            tg_user_id=810004,
            tg_chat_id=810004,
        )
        await session.commit()
        blocked = await session.scalar(
            select(m.Client.is_bot_blocked).where(m.Client.id == client_id)
        )

    assert blocked == 0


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
async def test_news_dedup_is_global(session_factory):
    item = NewsItem(
        source_code=NewsSource.LENTA,
        external_id="dedup-topic-1",
        topic_code="russia",
        title="Dedup topic",
        fetched_at=utcnow(),
    )
    same_article_all = item.model_copy(update={"topic_code": "all"})

    async with session_factory() as session:
        assert await repos.upsert_news_item(session, item) is True
        await session.commit()
        assert await repos.upsert_news_item(session, same_article_all) is False
        await session.commit()
        assert await repos.upsert_news_item(session, item) is False
        await session.commit()

        news_count = await session.scalar(
            select(func.count(m.NewsItem.id)).where(
                m.NewsItem.external_id == "dedup-topic-1"
            )
        )
        seen_count = await session.scalar(
            select(func.count(m.NewsSeen.id)).where(
                m.NewsSeen.external_id == "dedup-topic-1"
            )
        )

    assert news_count == 1
    assert seen_count == 1


@pytest.mark.asyncio
async def test_news_seen_blocks_same_article_after_news_delete(session_factory):
    item = NewsItem(
        source_code=NewsSource.LENTA,
        external_id="dedup-topic-2",
        topic_code="russia",
        title="Dedup topic 2",
        fetched_at=utcnow(),
    )
    same_article_all = item.model_copy(update={"topic_code": "all"})

    async with session_factory() as session:
        assert await repos.upsert_news_item(session, item) is True
        await session.commit()
        news_id = await session.scalar(
            select(m.NewsItem.id).where(
                m.NewsItem.external_id == "dedup-topic-2"
            )
        )
        await session.execute(delete(m.NewsItem).where(m.NewsItem.id == news_id))
        await session.commit()

        assert await repos.upsert_news_item(session, item) is False
        await session.commit()
        assert await repos.upsert_news_item(session, same_article_all) is False
        await session.commit()

        news_count = await session.scalar(
            select(func.count(m.NewsItem.id)).where(
                m.NewsItem.external_id == "dedup-topic-2"
            )
        )
        seen_count = await session.scalar(
            select(func.count(m.NewsSeen.id)).where(
                m.NewsSeen.external_id == "dedup-topic-2"
            )
        )

    assert news_count == 0
    assert seen_count == 1


@pytest.mark.asyncio
async def test_news_upsert_updates_image_urls(session_factory):
    item = NewsItem(
        source_code=NewsSource.LENTA,
        external_id="image-update-1",
        topic_code="russia",
        title="Image update",
        fetched_at=utcnow(),
    )

    async with session_factory() as session:
        assert await repos.upsert_news_item(session, item) is True
        item.image_url = "https://example.test/image.jpg"
        item.image_urls = ["https://example.test/image.jpg"]
        assert await repos.upsert_news_item(session, item) is False
        await session.commit()

        stored = await session.scalar(
            select(m.NewsItem.image_urls).where(
                m.NewsItem.external_id == "image-update-1"
            )
        )

    assert stored == ["https://example.test/image.jpg"]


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
    assert settings.generate_interval_sec == 900
    assert settings.generate_batch_size == 5


@pytest.mark.asyncio
async def test_two_minute_generation_interval_and_batch_size(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=810106,
            tg_channel_id=-100810000106,
        )
        await repos.save_settings(
            session,
            channel.id,
            generate_interval_sec=120,
            generate_batch_size=4,
        )
        await session.commit()
        settings = await repos.get_channel_settings(session, channel.id)
    assert settings.generate_interval_sec == 120
    assert settings.generate_batch_size == 4


@pytest.mark.asyncio
async def test_news_upsert_fills_missing_body(session_factory):
    item = NewsItem(
        source_code=NewsSource.LENTA,
        external_id="fill-body-1",
        topic_code="russia",
        title="Fill body",
        fetched_at=utcnow(),
    )
    async with session_factory() as session:
        assert await repos.upsert_news_item(session, item)
        item.body = "FULL ARTICLE BODY"
        item.snippet = "Lead"
        assert not await repos.upsert_news_item(session, item)
        await session.commit()
        stored = await session.scalar(
            select(m.NewsItem.body).where(
                m.NewsItem.external_id == "fill-body-1"
            )
        )
    assert stored == "FULL ARTICLE BODY"


@pytest.mark.asyncio
async def test_ripe_sources_use_source_poll_interval(session_factory):
    async with session_factory() as session:
        lenta = await repos.get_source_by_code(session, "lenta")
        assert lenta is not None
        await session.execute(
            update(m.Source)
            .where(m.Source.id == lenta.id)
            .values(last_parsed_at=utcnow())
        )
        await session.commit()

        ready_ids = {
            source.id for source in await repos.get_ripe_sources(session)
        }
        assert lenta.id not in ready_ids

        await session.execute(
            update(m.Source)
            .where(m.Source.id == lenta.id)
            .values(
                last_parsed_at=utcnow()
                - timedelta(seconds=lenta.poll_interval_sec + 1)
            )
        )
        await session.commit()

        ready_ids = {
            source.id for source in await repos.get_ripe_sources(session)
        }
        assert lenta.id in ready_ids


@pytest.mark.asyncio
async def test_generation_interval_rejects_over_24_hours(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=810107,
            tg_channel_id=-100810000107,
        )
        with pytest.raises(ValueError):
            await repos.save_settings(
                session,
                channel.id,
                generate_interval_sec=86401,
            )
        await repos.save_settings(
            session,
            channel.id,
            generate_interval_sec=86400,
        )
        await session.commit()
        settings = await repos.get_channel_settings(session, channel.id)
    assert settings.generate_interval_sec == 86400


@pytest.mark.asyncio
async def test_pick_fresh_grouped_news_skips_used(session_factory, make_channel, make_grouped_news):
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=810101, tg_channel_id=-100810000101)
        await repos.set_channel_topics(session, channel.id, ["russia"])
        used = await make_grouped_news(session)
        await _attach_lenta_source(session, used.id)
        await session.commit()

        await repos.create_draft(session, channel.id, used.id, "used cluster")
        await session.commit()
        assert await repos.pick_fresh_grouped_news(session, channel.id) is None

        fresh = await make_grouped_news(session)
        await _attach_lenta_source(session, fresh.id)
        await session.commit()
        picked = await repos.pick_fresh_grouped_news(session, channel.id)
        assert picked is not None
        assert picked.id == fresh.id


@pytest.mark.asyncio
async def test_pick_fresh_grouped_news_batch_is_fifo(
    session_factory,
    make_channel,
    make_grouped_news,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=810103,
            tg_channel_id=-100810000103,
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        first = await make_grouped_news(session, title="first")
        second = await make_grouped_news(session, title="second")
        third = await make_grouped_news(session, title="third")
        for group in (first, second, third):
            await _attach_lenta_source(session, group.id)
        await session.commit()

        batch = await repos.pick_fresh_grouped_news_batch(
            session,
            channel.id,
            limit=2,
        )
        waiting = await repos.count_fresh_grouped_news_for_channel(
            session,
            channel.id,
        )

    assert [group.id for group in batch] == [first.id, second.id]
    assert third.id not in [group.id for group in batch]
    assert waiting == 3


@pytest.mark.asyncio
async def test_channel_generation_diagnostics(
    session_factory,
    make_channel,
    make_grouped_news,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=810104,
            tg_channel_id=-100810000104,
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        group = await make_grouped_news(session, title="waiting")
        await _attach_lenta_source(session, group.id)
        await repos.upsert_job(session, channel.id, status="scheduled")
        await repos.update_topic_last_collected(session, "russia")
        await session.commit()

        diagnostics = await repos.get_channel_generation_diagnostics(
            session,
            channel.id,
        )

    assert diagnostics["waiting"] == 1
    assert diagnostics["job"] is not None
    assert diagnostics["job"].status == "scheduled"
    assert diagnostics["last_collected_at"] is not None


@pytest.mark.asyncio
async def test_channel_timezone_prefers_channel_and_falls_back_to_client(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=810105,
            tg_channel_id=-100810000105,
        )
        client = await session.get(m.Client, channel.created_by_client_id)
        assert client is not None
        client.timezone = "Asia/Tokyo"
        channel.timezone = "Europe/Berlin"
        await repos.set_channel_topics(session, channel.id, ["russia"])
        await repos.upsert_job(session, channel.id, status="scheduled")
        topic = await repos.get_topic_by_code(session, "russia")
        assert topic is not None
        topic_id = topic.id
        channel_id = channel.id
        await session.commit()

    async with session_factory() as session:
        info = await repos.get_channel_generation_info(session, channel_id)
        due = await repos.get_channels_due_for_generation(session)
        active = await repos.get_active_topic_channels(
            session,
            [topic_id],
        )

    assert info is not None
    assert info["timezone"] == "Europe/Berlin"
    assert due[0]["timezone"] == "Europe/Berlin"
    assert active[topic_id][0]["timezone"] == "Europe/Berlin"

    async with session_factory() as session:
        channel = await session.get(m.Channel, channel_id)
        assert channel is not None
        channel.timezone = None
        await session.commit()

    async with session_factory() as session:
        info = await repos.get_channel_generation_info(session, channel_id)
    assert info is not None
    assert info["timezone"] == "Asia/Tokyo"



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
async def test_detach_channel_soft_deletes_and_keeps_history(
    session_factory,
    make_channel,
    make_draft,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=810203,
            tg_channel_id=-100810000203,
        )
        draft = await make_draft(
            session,
            channel.id,
            status="approved",
        )
        publication_id = await repos.create_publication_sending(
            session,
            draft.id,
            channel.id,
        )
        await repos.upsert_job(session, channel.id, status="scheduled")
        invite_token = await repos.create_invite(
            session,
            channel.id,
            channel.created_by_client_id,
        )
        await repos.set_active_channel(
            session,
            channel.created_by_client_id,
            channel.id,
        )
        await repos.save_settings(session, channel.id, sleep_enabled=1)
        await session.commit()

        await repos.detach_channel(session, channel.id)
        await session.commit()

        channel_row = await session.get(m.Channel, channel.id)
        assert channel_row is not None
        assert channel_row.status == "removed"

        job = await session.scalar(
            select(m.Job).where(m.Job.channel_id == channel.id)
        )
        assert job is not None
        assert job.status == "paused"

        await session.refresh(draft)
        assert draft.status == "expired"

        assert await repos.list_client_channels(
            session,
            channel.created_by_client_id,
        ) == []

        preference = await session.get(
            m.ClientPreference,
            channel.created_by_client_id,
        )
        assert preference is not None
        assert preference.active_channel_id is None

        invite = await session.scalar(
            select(m.ChannelInvite).where(
                m.ChannelInvite.token == invite_token
            )
        )
        assert invite is not None
        assert invite.revoked_at is not None

        # History stays, so unlink does not hit publications.draft_id FK.
        assert await session.get(m.Publication, publication_id) is not None
        assert await session.get(m.Draft, draft.id) is not None
        settings = await repos.get_channel_settings(session, channel.id)
        assert settings is not None
        assert settings.sleep_enabled == 0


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

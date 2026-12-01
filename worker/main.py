import logging
from datetime import timedelta
from urllib.parse import urlparse

from arq import cron
from arq.connections import RedisSettings

from config import settings
from db import models as m
from db import repos
from db.session import make_engine, make_session_factory, utcnow
from notifications import notify_chat
from worker.cleanup import archive_expired_grouped_news
from worker.drafts_cleanup import cleanup_drafts
from worker.generation import generate_now, tick_generator
from worker.publishing import publish_draft


logger = logging.getLogger(__name__)
SLEEP_GROUP_INTERVAL_SEC = 3600


def _redis_settings() -> RedisSettings:
    parsed = urlparse(settings.redis_url)
    database = parsed.path.lstrip("/")

    return RedisSettings(
        host=parsed.hostname or "localhost",
        port=parsed.port or 6379,
        database=int(database) if database else 0,
    )


async def on_startup(ctx: dict) -> None:
    engine = make_engine()
    ctx["engine"] = engine
    ctx["session_factory"] = make_session_factory(engine)

    # Ensure every active channel has a generation job (backfill for channels
    # that were bound but never completed the settings flow).
    async with ctx["session_factory"]() as session:
        backfilled = await repos.backfill_jobs(session)
        await session.commit()
    if backfilled:
        logger.info("backfill jobs создано: %s", backfilled)

    from aiogram import Bot
    from aiogram.client.session.aiohttp import AiohttpSession

    session = AiohttpSession(proxy=settings.proxy_url) if settings.proxy_url else None
    ctx["bot"] = Bot(token=settings.bot_token, session=session)

    from split.dev import DevSplit

    if settings.use_stubs:
        from llm.mock import MockLLMClient

        ctx["llm"] = MockLLMClient()
        ctx["split"] = DevSplit(ctx["session_factory"])
    else:
        from llm.deepseek import (
            build_generator_client,
            build_grouper_client,
        )
        from split.grouping import GroupingSplitter

        ctx["llm"] = build_generator_client()
        ctx["split"] = GroupingSplitter(
            ctx["session_factory"],
            build_grouper_client(),
        )


async def on_shutdown(ctx: dict) -> None:
    if "bot" in ctx:
        await ctx["bot"].session.close()
    await ctx["engine"].dispose()


async def tick_collector(ctx: dict) -> None:
    session_factory = ctx["session_factory"]
    split = ctx["split"]
    async with session_factory() as session:
        try:
            ripe_topics = await repos.get_ripe_topics(session)
        except Exception:
            await session.rollback()
            logger.exception("Не удалось получить созревшие топики")
            return

        if not ripe_topics:
            logger.info("нет созревших топиков")
            return

        for topic_code in ripe_topics:
            try:
                new_count = await split.collect(topic_code)
                active = await repos.has_active_topic_channels(
                    session,
                    topic_code,
                )
                if not active:
                    last_grouped = await repos.get_topic_last_grouped(
                        session,
                        topic_code,
                    )
                    if (
                        last_grouped is not None
                        and utcnow() - last_grouped
                        < timedelta(seconds=SLEEP_GROUP_INTERVAL_SEC)
                    ):
                        await repos.update_topic_last_collected(
                            session, topic_code
                        )
                        await session.commit()
                        logger.info(
                            "topic=%s new=%s grouped=0 (sleep throttle)",
                            topic_code,
                            new_count,
                        )
                        continue
                grouped_count = await split.cluster(topic_code)
                await repos.update_topic_last_collected(session, topic_code)
                await session.commit()
                logger.info(
                    "topic=%s new=%s grouped=%s",
                    topic_code,
                    new_count,
                    grouped_count,
                )
            except Exception:
                await session.rollback()
                logger.exception("Ошибка сбора топика %s", topic_code)


async def cleanup_ttl(ctx: dict) -> None:
    session_factory = ctx["session_factory"]
    async with session_factory() as session:
        archive_stats = await archive_expired_grouped_news(session)
        new_deleted = await repos.delete_expired_news(session)
        seen_deleted = await repos.delete_expired_news_seen(session)
        buffer_deleted = await repos.delete_expired_grouped_news_buffer(session)
        notifications_deleted = await repos.delete_expired_notification_log(
            session
        )
        images_deleted = await repos.delete_expired_image_cache(session)
        await session.commit()

    logger.info(
        "TTL cleanup: expired_groups=%s buffered_groups=%s "
        "deleted_news=%s deleted_seen=%s deleted_buffer=%s "
        "deleted_notifications=%s deleted_images=%s",
        archive_stats["expired_groups"],
        archive_stats["buffered_groups"],
        new_deleted + archive_stats["deleted_news"],
        seen_deleted,
        buffer_deleted,
        notifications_deleted,
        images_deleted,
    )


async def recover_stale_publications(ctx: dict) -> None:
    session_factory = ctx["session_factory"]
    async with session_factory() as session:
        stale = await repos.fail_stale_publications(
            session,
            older_than_minutes=15,
        )
        for item in stale:
            session.add(
                m.NotificationLog(
                    client_id=item["owner_client_id"],
                    channel_id=item["channel_id"],
                    kind="publish_stale",
                    payload={"draft_id": item["draft_id"]},
                    created_at=utcnow(),
                )
            )
        await session.commit()

    for item in stale:
        if item["owner_chat_id"] is None:
            continue
        await notify_chat(
            ctx["bot"],
            item["owner_chat_id"],
            f"⚠️ Публикация черновика {item['draft_id']} зависла "
            "и помечена failed. Проверьте канал.",
            session_factory=ctx["session_factory"],
        )

    if stale:
        logger.warning("stale publications found: %s", len(stale))


class WorkerSettings:
    functions = [publish_draft, generate_now]
    cron_jobs = [
        cron(
            tick_collector,
            second={0, 30},
            run_at_startup=True,
            timeout=300,
        ),
        cron(tick_generator, second={15, 45}, timeout=600),
        cron(cleanup_ttl, minute={0}, timeout=300),
        cron(cleanup_drafts, minute={5, 20, 35, 50}, timeout=300),
        cron(
            recover_stale_publications,
            minute=set(range(0, 60, 5)),
            timeout=120,
        ),
    ]
    on_startup = on_startup
    on_shutdown = on_shutdown
    redis_settings = _redis_settings()
    # Publish retries can sleep 30 + 120 + 600 seconds.
    job_timeout = 900
    allow_abort_jobs = True

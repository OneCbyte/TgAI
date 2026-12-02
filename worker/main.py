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
from redis_keys import topic_lock
from redis_lock import redis_lock
from runtime_guard import verify_runtime_identity
from bot.keyboards import retry_publication_keyboard
from worker.cleanup import archive_expired_grouped_news
from worker.drafts_cleanup import cleanup_drafts
from worker.generation import generate_now, tick_generator
from worker.publishing import publish_draft


logger = logging.getLogger(__name__)
SLEEP_GROUP_INTERVAL_SEC = 3600
TOPIC_LOCK_TTL_SEC = 600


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

    from aiogram import Bot
    from aiogram.client.session.aiohttp import AiohttpSession

    session = AiohttpSession(proxy=settings.proxy_url) if settings.proxy_url else None
    ctx["bot"] = Bot(token=settings.bot_token, session=session)

    try:
        await verify_runtime_identity(ctx["bot"])
    except Exception:
        await ctx["bot"].session.close()
        await engine.dispose()
        raise

    # Ensure every active channel has a generation job (backfill for channels
    # that were bound but never completed the settings flow).
    async with ctx["session_factory"]() as session:
        backfilled = await repos.backfill_jobs(session)
        await session.commit()
    if backfilled:
        logger.info("backfill jobs создано: %s", backfilled)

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


async def _collect_topic(ctx: dict, topic_code: str) -> None:
    session_factory = ctx["session_factory"]
    split = ctx["split"]

    try:
        new_count = await split.collect(topic_code)
    except Exception:
        logger.exception("Ошибка сбора топика %s", topic_code)
        return

    try:
        async with session_factory() as session:
            active = await repos.has_active_topic_channels(
                session,
                topic_code,
            )
            last_grouped = await repos.get_topic_last_grouped(
                session,
                topic_code,
            )
    except Exception:
        logger.exception("Не удалось проверить состояние топика %s", topic_code)
        return

    if (
        not active
        and last_grouped is not None
        and utcnow() - last_grouped
        < timedelta(seconds=SLEEP_GROUP_INTERVAL_SEC)
    ):
        try:
            async with session_factory() as session:
                await repos.update_topic_last_collected(session, topic_code)
                await session.commit()
        except Exception:
            logger.exception(
                "Не удалось обновить last_collected темы %s",
                topic_code,
            )
            return
        logger.info(
            "topic=%s new=%s grouped=0 (sleep throttle)",
            topic_code,
            new_count,
        )
        return

    try:
        grouped_count = await split.cluster(topic_code)
    except Exception:
        logger.exception("Ошибка группировки топика %s", topic_code)
        return

    try:
        async with session_factory() as session:
            await repos.update_topic_last_collected(session, topic_code)
            await session.commit()
    except Exception:
        logger.exception(
            "Не удалось обновить last_collected темы %s",
            topic_code,
        )
        return

    logger.info(
        "topic=%s new=%s grouped=%s",
        topic_code,
        new_count,
        grouped_count,
    )


async def tick_collector(ctx: dict) -> None:
    session_factory = ctx["session_factory"]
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
        async with redis_lock(
            ctx.get("redis"),
            topic_lock(topic_code),
            TOPIC_LOCK_TTL_SEC,
        ) as acquired:
            if not acquired:
                logger.info(
                    "сбор топика уже выполняется topic=%s",
                    topic_code,
                )
                continue
            await _collect_topic(ctx, topic_code)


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
            if item["owner_client_id"] is None:
                continue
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
            reply_markup=retry_publication_keyboard(item["draft_id"]),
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

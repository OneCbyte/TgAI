import logging

from arq import cron
from arq.connections import RedisSettings

from config import settings
from db import models as m
from db import repos
from db.session import make_engine, make_session_factory, utcnow
from notifications import notify_chat, notify_operator
from redis_config import build_redis_settings
from redis_keys import source_lock
from routing.service import route_groups
from redis_lock import redis_lock
from runtime_guard import verify_runtime_identity
from bot.keyboards import retry_publication_keyboard
from worker.cleanup import cleanup_expired_grouped_news
from worker.drafts_cleanup import cleanup_drafts
from worker.generation import generate_now, tick_generator
from worker.publishing import publish_draft


logger = logging.getLogger(__name__)
SOURCE_LOCK_TTL_SEC = 600


def _redis_settings() -> RedisSettings:
    return build_redis_settings(settings.redis_url)


async def on_startup(ctx: dict) -> None:
    engine = make_engine()
    ctx["engine"] = engine
    ctx["session_factory"] = make_session_factory(engine)

    from llm.usage import (
        build_db_usage_recorder,
        set_usage_recorder,
    )

    set_usage_recorder(build_db_usage_recorder(ctx["session_factory"]))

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
        build_router_client,
    )
    from split.grouping import GroupingSplitter

    grouper_llm = build_grouper_client()
    ctx["llm"] = build_generator_client()
    ctx["routing_llm"] = build_router_client()
    ctx["split"] = GroupingSplitter(
        ctx["session_factory"],
        grouper_llm,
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
            ripe_sources = await repos.get_ripe_sources(session)
        except Exception:
            await session.rollback()
            logger.exception("Не удалось получить готовые источники")
            return

    if not ripe_sources:
        logger.info("нет готовых источников")

    total_new = 0
    for source in ripe_sources:
        async with redis_lock(
            ctx.get("redis"),
            source_lock(source.id),
            SOURCE_LOCK_TTL_SEC,
        ) as acquired:
            if not acquired:
                logger.info(
                    "сбор источника уже выполняется source_id=%s",
                    source.id,
                )
                continue
            try:
                total_new += await split.collect(source.id)
            except Exception:
                logger.exception(
                    "Ошибка сбора источника source_id=%s",
                    source.id,
                )
                if getattr(source, "kind", None) == "telegram":
                    async with session_factory() as session:
                        marked = await repos.mark_telegram_source_error(
                            session,
                            source.id,
                        )
                        await session.commit()
                    if (
                        marked is not None
                        and marked[1] == "paused"
                        and ctx.get("bot") is not None
                    ):
                        await notify_operator(
                            ctx["bot"],
                            f"⚠️ Telegram-источник {source.code} остановлен "
                            f"после {marked[0]} ошибок подряд. "
                            "Проверьте session и доступность канала.",
                        )
            else:
                if getattr(source, "kind", None) == "telegram":
                    async with session_factory() as session:
                        await repos.mark_telegram_source_success(
                            session,
                            source.id,
                        )
                        await session.commit()

    async with session_factory() as session:
        try:
            due = await repos.grouping_is_due(session)
        except Exception:
            await session.rollback()
            logger.exception("Не удалось проверить триггер группировки")
            return

    if not due:
        logger.info(
            "sources=%s new=%s grouped=0 (trigger not ready)",
            len(ripe_sources),
            total_new,
        )
        return

    try:
        grouped_count = await split.cluster()
    except Exception:
        logger.exception("Ошибка глобальной группировки")
        return

    logger.info(
        "sources=%s new=%s grouped=%s",
        len(ripe_sources),
        total_new,
        grouped_count,
    )


async def cleanup_ttl(ctx: dict) -> None:
    session_factory = ctx["session_factory"]
    async with session_factory() as session:
        group_stats = await cleanup_expired_grouped_news(session)
        new_deleted = await repos.delete_expired_news(session)
        seen_deleted = await repos.delete_expired_news_seen(session)
        history_deleted = await repos.delete_expired_event_history(session)
        journal_deleted = await repos.delete_expired_consumption_journal(
            session
        )
        notifications_deleted = await repos.delete_expired_notification_log(
            session
        )
        images_deleted = await repos.delete_expired_image_cache(session)
        await session.commit()

    logger.info(
        "TTL cleanup: expired_groups=%s deleted_groups=%s "
        "deleted_news=%s deleted_seen=%s deleted_history=%s "
        "deleted_journal=%s deleted_notifications=%s deleted_images=%s",
        group_stats["expired_groups"],
        group_stats["deleted_groups"],
        new_deleted + group_stats["deleted_news"],
        seen_deleted,
        history_deleted,
        journal_deleted,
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
        cron(route_groups, minute=set(range(2, 60, 5)), timeout=900),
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

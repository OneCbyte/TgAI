import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select

from bot.previews import fanout_draft_preview
from db import models as m
from db import repos
from db.session import utcnow
from gen.generate import generate_post_from_group, resolve_max_chars
from llm.usage import usage_scope
from notifications import notify_chat, notify_operator
from redis_keys import channel_lock
from redis_lock import redis_lock
from text.links import contains_bare_url


logger = logging.getLogger(__name__)

CHANNEL_LOCK_TTL_SEC = 300
INCIDENT_THRESHOLD = 3
FAILURE_BACKOFF_SEC = (60, 300, 900, 3600)


class EmptyGenerationError(RuntimeError):
    pass


def _failure_backoff_seconds(consecutive_failures: int) -> int:
    index = min(max(consecutive_failures - 1, 0), len(FAILURE_BACKOFF_SEC) - 1)
    return FAILURE_BACKOFF_SEC[index]


def _block_meta(block) -> dict | None:
    if block is None:
        return None
    return {
        "id": block.id,
        "code": block.code,
        "version": block.version,
        "is_system": int(block.is_system),
    }


def is_quiet_now(info: dict, now: datetime | None = None) -> bool:
    if not info.get("quiet_enabled"):
        return False
    quiet_from = info.get("quiet_from")
    quiet_to = info.get("quiet_to")
    if quiet_from is None or quiet_to is None:
        return False

    tz_name = info.get("timezone") or "Europe/Moscow"
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("Europe/Moscow")

    local_now = (now or datetime.now(timezone.utc)).astimezone(tz)
    current = local_now.time()
    if quiet_from <= quiet_to:
        return quiet_from <= current < quiet_to
    return current >= quiet_from or current < quiet_to


async def _reschedule(
    session,
    channel_id: int,
    interval_sec: int,
    *,
    reset_incident: bool = True,
) -> None:
    await repos.set_job_status(
        session,
        channel_id,
        status="scheduled",
        next_run_at=utcnow() + timedelta(seconds=interval_sec),
        last_run_at=utcnow(),
        reset_incident=reset_incident,
    )


async def _record_generation_failure(
    ctx: dict,
    channel_id: int,
    error: Exception,
) -> None:
    session_factory = ctx["session_factory"]
    notified = False
    consecutive = 0
    async with session_factory() as session:
        job = await session.scalar(
            select(m.Job)
            .where(m.Job.channel_id == channel_id)
            .with_for_update()
        )
        if job is None:
            return
        if job.status == "paused":
            return

        job.consecutive_failures = (job.consecutive_failures or 0) + 1
        job.last_error = str(error)[:512]
        job.status = "scheduled"
        job.next_run_at = utcnow() + timedelta(
            seconds=_failure_backoff_seconds(job.consecutive_failures)
        )
        job.last_run_at = utcnow()
        consecutive = job.consecutive_failures
        if consecutive >= INCIDENT_THRESHOLD and job.error_notified_at is None:
            job.error_notified_at = utcnow()
            notified = True
        await session.commit()

    if notified:
        await notify_operator(
            ctx["bot"],
            f"⚠️ Генерация канала {channel_id} падает {consecutive} раз подряд: {error}"[
                :4000
            ],
        )


async def generate_for_channel(ctx: dict, info: dict) -> int | None:
    channel_id = info["channel_id"]
    redis = ctx.get("redis")
    lock_key = channel_lock(channel_id)
    if redis is None:
        return await _generate_for_channel_locked(ctx, info)

    async with redis_lock(redis, lock_key, CHANNEL_LOCK_TTL_SEC) as acquired:
        if not acquired:
            logger.info(
                "цикл генерации уже выполняется channel=%s",
                channel_id,
            )
            return None
        return await _generate_for_channel_locked(ctx, info)


async def _generate_for_channel_locked(ctx: dict, info: dict) -> int:
    channel_id = info["channel_id"]
    interval_sec = info["generate_interval_sec"]
    drafts_limit = info["drafts_limit"]
    mode = info["mode"]
    batch_size = int(info.get("generate_batch_size") or 1)
    if mode != "manual":
        batch_size = 1
    batch_size = max(1, min(batch_size, 10))
    session_factory = ctx["session_factory"]
    llm_client = ctx["llm"]

    created: list[tuple[int, str, bool]] = []
    channel_label = str(channel_id)
    last_error: Exception | None = None

    force = bool(info.get("force"))
    async with session_factory() as session:
        if not force and info.get("sleep_enabled"):
            logger.info("режим сна, генерация пропущена channel=%s", channel_id)
            await _reschedule(session, channel_id, interval_sec)
            await session.commit()
            return 0

        if not force and is_quiet_now(info):
            logger.info("тихие часы, генерация пропущена channel=%s", channel_id)
            await _reschedule(session, channel_id, interval_sec)
            await session.commit()
            return 0

        if mode == "manual":
            pending = await repos.count_pending_drafts(session, channel_id)
            if pending >= drafts_limit:
                logger.info("очередь черновиков полна channel=%s", channel_id)
                await _reschedule(session, channel_id, interval_sec)
                await session.commit()
                return 0
            batch_size = min(batch_size, drafts_limit - pending)

        visible_source_ids = await repos.get_visible_source_ids(
            session,
            channel_id,
        )
        groups = await repos.pick_fresh_grouped_news_batch(
            session,
            channel_id,
            limit=batch_size,
        )
        if not groups:
            logger.info("нет свежих событий channel=%s", channel_id)
            await _reschedule(session, channel_id, interval_sec)
            await session.commit()
            return 0

        selection = await repos.get_channel_prompt_selection(
            session,
            channel_id,
        )
        style_block = selection["style"]
        persona_block = selection["persona"]
        emotion_block = selection["emotion"]
        max_chars = resolve_max_chars(
            info.get("post_length", "medium"),
            info.get("post_length_custom"),
        )

    for group in groups:
        async with session_factory() as session:
            all_sources = await repos.get_grouped_news_sources(
                session,
                group.id,
            )
            sources = [
                source
                for source in all_sources
                if source.source_id in visible_source_ids
            ]
            if not sources:
                logger.warning(
                    "у группы нет разрешённых источников "
                    "group=%s channel=%s; пропускаю",
                    group.id,
                    channel_id,
                )
                await repos.mark_group_consumed(
                    session,
                    channel_id,
                    group.id,
                    kind="skipped",
                )
                await session.commit()
                continue

            topic = await session.get(m.Topic, group.topic_id)
            topic_name = (
                topic.name_ru
                if topic is not None
                else str(group.topic_id)
            )
            image_urls = await repos.get_grouped_news_image_urls(
                session,
                group.id,
                source_ids=visible_source_ids,
            )

        projected_title = (
            sources[0].title
            if len(sources) < len(all_sources)
            else group.title
        )
        try:
            with usage_scope(
                channel_id=channel_id,
                purpose="generation",
            ):
                text = await generate_post_from_group(
                    group,
                    sources,
                    topic_name,
                    llm_client,
                    post_length=info.get("post_length", "medium"),
                    post_length_custom=info.get("post_length_custom"),
                    style_prompt=(
                        style_block.body if style_block is not None else None
                    ),
                    persona_prompt=(
                        persona_block.body
                        if persona_block is not None
                        else None
                    ),
                    emotion_prompt=(
                        emotion_block.body
                        if emotion_block is not None
                        else None
                    ),
                    title_override=projected_title,
                )
        except Exception as exc:
            last_error = exc
            logger.exception(
                "generation failed channel=%s group=%s",
                channel_id,
                group.id,
            )
            continue

        if not text.strip():
            last_error = EmptyGenerationError(
                f"LLM returned empty text for group {group.id}"
            )
            logger.error(
                "generation returned empty text channel=%s group=%s mode=%s",
                channel_id,
                group.id,
                mode,
            )
            continue

        needs_manual_review = mode == "auto" and contains_bare_url(text)
        if needs_manual_review:
            logger.warning(
                "auto generation contains a bare URL; switching to manual "
                "review channel=%s group=%s",
                channel_id,
                group.id,
            )
        auto_approved = mode == "auto" and not needs_manual_review

        source_links = None
        if info.get("show_source_links"):
            source_links = [
                {"source_name": source.source_name, "url": source.url}
                for source in sources
            ]
        model = getattr(llm_client, "model", None)
        if not isinstance(model, str):
            model = None
        generation_meta = {
            "style": _block_meta(style_block),
            "persona": _block_meta(persona_block),
            "emotion": _block_meta(emotion_block),
            "max_chars": max_chars,
            "model": model,
            "source_count": len(sources),
        }
        if auto_approved:
            generation_meta["auto_approved"] = True

        try:
            async with session_factory() as session:
                draft_id = await repos.create_draft(
                    session,
                    channel_id,
                    group.id,
                    text,
                    image_urls=image_urls,
                    source_links=source_links,
                    generation_meta=generation_meta,
                    consumption_kind="auto" if auto_approved else "draft",
                )
                if auto_approved:
                    await repos.set_draft_status(session, draft_id, "approved")
                await session.commit()
        except repos.DraftLimitExceeded:
            logger.info("очередь черновиков полна channel=%s", channel_id)
            break

        created.append((draft_id, text, needs_manual_review))
        logger.info(
            "создан черновик %s из группы %s channel=%s",
            draft_id,
            group.id,
            channel_id,
        )

    async with session_factory() as session:
        channel = await repos.get_channel_by_id(session, channel_id)
        channel_label = (
            channel.title or channel.username or str(channel.id)
            if channel is not None
            else str(channel_id)
        )
        await _reschedule(
            session,
            channel_id,
            interval_sec,
            reset_incident=last_error is None,
        )
        await session.commit()

    if not created:
        if last_error is not None:
            raise last_error
        return 0

    logger.info(
        "цикл генерации channel=%s создал драфтов: %s mode=%s",
        channel_id,
        len(created),
        mode,
    )

    if mode == "auto":
        for draft_id, _, needs_review in created:
            if not needs_review:
                await ctx["redis"].enqueue_job("publish_draft", draft_id)

    for draft_id, text, needs_review in created:
        if mode == "auto" and not needs_review:
            continue
        try:
            async with session_factory() as preview_session:
                sent_count = await fanout_draft_preview(
                    ctx["bot"],
                    preview_session,
                    draft_id,
                    text,
                    version=1,
                    channel_title=channel_label,
                )
        except Exception:
            logger.exception(
                "не удалось отправить превью draft=%s channel=%s",
                draft_id,
                channel_id,
            )
            continue
        logger.info(
            "превью черновика %s отправлено участникам: %s",
            draft_id,
            sent_count,
        )

    return len(created)


async def generate_now(
    ctx: dict,
    channel_id: int,
    chat_id: int | None = None,
) -> None:
    session_factory = ctx["session_factory"]
    async with session_factory() as session:
        info = await repos.get_channel_generation_info(session, channel_id)
        waiting = await repos.count_fresh_grouped_news_for_channel(
            session,
            channel_id,
        )
        pending = await repos.count_pending_drafts(session, channel_id)

    if info is None:
        if chat_id is not None:
            await notify_chat(
                ctx["bot"],
                chat_id,
                "Канал не найден или недоступен для генерации.",
            )
        return

    if waiting <= 0:
        if chat_id is not None:
            await notify_chat(
                ctx["bot"],
                chat_id,
                "Нет свежих новостей для генерации.",
            )
        return

    if pending >= info["drafts_limit"]:
        if chat_id is not None:
            await notify_chat(
                ctx["bot"],
                chat_id,
                "Очередь черновиков заполнена.",
            )
        return

    info["force"] = True
    try:
        created = await generate_for_channel(ctx, info)
    except Exception as exc:
        logger.exception(
            "priority generation failed channel=%s",
            channel_id,
        )
        try:
            await _record_generation_failure(ctx, channel_id, exc)
        except Exception:
            logger.exception(
                "failed to record priority generation failure channel=%s",
                channel_id,
            )
        if chat_id is not None:
            await notify_chat(
                ctx["bot"],
                chat_id,
                "Не удалось выполнить генерацию. Попробуйте позже.",
            )
        return

    if chat_id is None:
        return
    if created is None:
        text = "Генерация уже выполняется."
    elif created == 0:
        text = "Генерация завершена: новых черновиков нет."
    else:
        text = f"Готово: создано черновиков — {created}."
    await notify_chat(ctx["bot"], chat_id, text)


async def tick_generator(ctx: dict) -> None:
    session_factory = ctx["session_factory"]
    async with session_factory() as session:
        due_channels = await repos.get_channels_due_for_generation(session)

    for info in due_channels:
        try:
            await generate_for_channel(ctx, info)
        except Exception as exc:
            logger.exception(
                "generation failed channel=%s",
                info["channel_id"],
            )
            try:
                await _record_generation_failure(ctx, info["channel_id"], exc)
            except Exception:
                logger.exception(
                    "failed to record generation incident channel=%s",
                    info["channel_id"],
                )

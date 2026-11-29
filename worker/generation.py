import logging
from datetime import timedelta

from bot.previews import fanout_draft_preview
from db import repos
from db.session import utcnow
from gen.generate import generate_post


logger = logging.getLogger(__name__)


async def _reschedule(session, channel_id: int, interval_sec: int) -> None:
    await repos.set_job_status(
        session,
        channel_id,
        status="scheduled",
        next_run_at=utcnow() + timedelta(seconds=interval_sec),
        last_run_at=utcnow(),
    )


async def generate_for_channel(ctx: dict, info: dict) -> None:
    channel_id = info["channel_id"]
    interval_sec = info["generate_interval_sec"]
    drafts_limit = info["drafts_limit"]
    mode = info["mode"]
    session_factory = ctx["session_factory"]
    llm_client = ctx["llm"]

    async with session_factory() as session:
        if mode == "manual":
            pending = await repos.count_pending_drafts(session, channel_id)
            if pending >= drafts_limit:
                logger.info("очередь черновиков полна channel=%s", channel_id)
                await _reschedule(session, channel_id, interval_sec)
                await session.commit()
                return

        cluster = await repos.pick_fresh_cluster(session, channel_id)
        if cluster is None:
            logger.info("нет свежих событий channel=%s", channel_id)
            await _reschedule(session, channel_id, interval_sec)
            await session.commit()
            return

        text = await generate_post(cluster, llm_client)
        try:
            image_urls = await repos.get_cluster_image_urls(session, cluster.id)
            draft_id = await repos.create_draft(
                session,
                channel_id,
                cluster.id,
                text,
                image_urls=image_urls,
            )
        except repos.DraftLimitExceeded:
            logger.info("очередь черновиков полна channel=%s", channel_id)
            await _reschedule(session, channel_id, interval_sec)
            await session.commit()
            return

        if mode == "auto":
            await repos.set_draft_status(session, draft_id, "approved")

        channel = await repos.get_channel_by_id(session, channel_id)
        channel_label = (
            channel.title or channel.username or str(channel.id)
            if channel is not None
            else str(channel_id)
        )
        await _reschedule(session, channel_id, interval_sec)
        await session.commit()

    logger.info(
        "создан черновик %s из кластера %s",
        draft_id,
        cluster.id,
    )

    if mode == "auto":
        await ctx["redis"].enqueue_job("publish_draft", draft_id)
    elif mode == "manual":
        async with session_factory() as preview_session:
            sent_count = await fanout_draft_preview(
                ctx["bot"],
                preview_session,
                draft_id,
                text,
                version=1,
                channel_title=channel_label,
            )
        logger.info(
            "превью черновика %s отправлено участникам: %s",
            draft_id,
            sent_count,
        )


async def tick_generator(ctx: dict) -> None:
    session_factory = ctx["session_factory"]
    async with session_factory() as session:
        due_channels = await repos.get_channels_due_for_generation(session)

    for info in due_channels:
        try:
            await generate_for_channel(ctx, info)
        except Exception:
            logger.exception(
                "generation failed channel=%s",
                info["channel_id"],
            )

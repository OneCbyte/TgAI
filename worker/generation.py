import logging
from datetime import timedelta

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
            draft_id = await repos.create_draft(
                session,
                channel_id,
                cluster.id,
                text,
            )
        except repos.DraftLimitExceeded:
            logger.info("очередь черновиков полна channel=%s", channel_id)
            await _reschedule(session, channel_id, interval_sec)
            await session.commit()
            return

        await _reschedule(session, channel_id, interval_sec)
        await session.commit()
        logger.info(
            "создан черновик %s из кластера %s",
            draft_id,
            cluster.id,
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

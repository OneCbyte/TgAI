import pytest
from sqlalchemy import select

from db import models as m
from db import repos


async def _attach_source(session, group_id: int, code: str) -> None:
    source_id = await session.scalar(
        select(m.Source.id).where(m.Source.code == code)
    )
    assert source_id is not None
    await repos.insert_grouped_news_source_data(
        session,
        grouped_news_id=group_id,
        news_item_id=None,
        source_id=source_id,
        source_name=code,
        title=f"{code} title",
        body=f"{code} body",
        url=f"https://example.test/{code}",
        published_at=None,
        position=0,
    )


@pytest.mark.asyncio
async def test_channel_metrics_aggregate(
    session_factory,
    make_channel,
    make_grouped_news,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=810301,
            tg_channel_id=-100810000301,
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        published_group = await make_grouped_news(
            session,
            topic_code="russia",
            title="Published",
        )
        await _attach_source(session, published_group.id, "lenta")
        await _attach_source(session, published_group.id, "rbc")
        draft_id = await repos.create_draft(
            session,
            channel.id,
            published_group.id,
            "published text",
        )
        await repos.set_draft_status(
            session,
            draft_id,
            "published",
            decided_by_client_id=channel.created_by_client_id,
        )
        publication_id = await repos.create_publication_sending(
            session,
            draft_id,
            channel.id,
        )
        await repos.mark_publication_sent(session, publication_id, 777)

        rejected_id = await repos.create_draft(
            session,
            channel.id,
            None,
            "rejected text",
            source="manual",
        )
        await repos.set_draft_status(
            session,
            rejected_id,
            "rejected",
            decided_by_client_id=channel.created_by_client_id,
        )

        unmatched_group = await make_grouped_news(
            session,
            topic_code="world",
            title="Unmatched",
        )
        await _attach_source(session, unmatched_group.id, "lenta")

        queued_group = await make_grouped_news(
            session,
            topic_code="russia",
            title="Queued",
        )
        await _attach_source(session, queued_group.id, "lenta")

        await repos.record_llm_usage(
            session,
            channel_id=channel.id,
            purpose="generation",
            model="test-model",
            prompt_tokens=10,
            completion_tokens=5,
        )
        await session.commit()
        channel_id = channel.id

    async with session_factory() as session:
        metrics = await repos.get_channel_metrics(
            session,
            channel_id,
            days=7,
        )
        usage = await repos.get_llm_usage_summary(
            session,
            days=7,
            channel_id=channel_id,
        )

    assert metrics["topic_posts"] == [
        {"code": "russia", "name": "Россия", "count": 1}
    ]
    assert metrics["approved"] == 1
    assert metrics["rejected"] == 1
    assert metrics["last_match_at"] is not None
    assert metrics["queue"] == 1
    assert metrics["published_total"] == 1
    assert metrics["events"] == 3
    assert metrics["avg_sources"] == pytest.approx(1.33)
    assert metrics["multi_source_events"] == 1
    assert metrics["multi_source_share"] == pytest.approx(1 / 3)
    assert metrics["unmatched"] == 1
    assert metrics["llm_tokens"] == 15
    assert metrics["llm_calls"] == 1
    assert usage == {"tokens": 15, "calls": 1}

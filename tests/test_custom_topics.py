import pytest
from sqlalchemy import func, select

from db import models as m
from db import repos
from db.repos_core import AccessDenied


def _topic_kwargs(channel, client_id, index: int = 1) -> dict:
    return {
        "channel_id": channel.id,
        "created_by_client_id": client_id,
        "name": f"Тема {index}",
        "description": "Подробное описание темы для проверки",
        "scope_mode": "broad",
    }


@pytest.mark.asyncio
async def test_create_custom_topic_with_owner_and_broad_topics(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=950001,
            tg_channel_id=-100950000001,
        )
        owner_id = channel.created_by_client_id
        topic_id = await repos.create_custom_topic(
            session,
            **_topic_kwargs(channel, owner_id),
        )
        topic = await repos.get_custom_topic(session, topic_id)
        broad_topic = await session.scalar(
            select(m.Topic.id).where(m.Topic.code == "russia")
        )
        assert topic is not None
        assert broad_topic is not None
        await repos.set_custom_topic_topics(session, topic_id, [broad_topic])
        await session.commit()

        selected = await repos.list_custom_topic_topics(session, topic_id)

    assert topic.version == 2
    assert topic.status == "draft"
    assert topic.strictness == "norm"
    assert [item.code for item in selected] == ["russia"]


@pytest.mark.asyncio
async def test_custom_topic_limit_is_transactional(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=950002,
            tg_channel_id=-100950000002,
        )
        owner_id = channel.created_by_client_id
        topic_ids = []
        for index in range(repos.CUSTOM_TOPICS_LIMIT):
            topic_ids.append(
                await repos.create_custom_topic(
                    session,
                    **_topic_kwargs(channel, owner_id, index),
                )
            )
        await session.commit()

        with pytest.raises(repos.CustomTopicLimitExceeded):
            await repos.create_custom_topic(
                session,
                **_topic_kwargs(channel, owner_id, 99),
            )

        assert await repos.delete_custom_topic(session, topic_ids[0])
        await session.commit()
        new_id = await repos.create_custom_topic(
            session,
            **_topic_kwargs(channel, owner_id, 100),
        )
        await session.commit()
        count = await session.scalar(
            select(func.count(m.CustomTopic.id)).where(
                m.CustomTopic.channel_id == channel.id
            )
        )

    assert new_id is not None
    assert count == repos.CUSTOM_TOPICS_LIMIT


@pytest.mark.asyncio
async def test_custom_topic_requires_owner_or_admin(
    session_factory,
    make_channel,
    make_client,
    make_membership,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=950003,
            tg_channel_id=-100950000003,
        )
        owner_id = channel.created_by_client_id
        admin_id = await make_client(session, tg_user_id=950004)
        outsider_id = await make_client(session, tg_user_id=950005)
        await make_membership(
            session,
            channel.id,
            admin_id,
            role="admin",
        )
        await session.commit()

        await repos.create_custom_topic(
            session,
            **_topic_kwargs(channel, admin_id),
        )
        with pytest.raises(AccessDenied):
            await repos.create_custom_topic(
                session,
                **_topic_kwargs(channel, outsider_id),
            )

        admin_topic = await repos.create_custom_topic(
            session,
            **_topic_kwargs(channel, owner_id, 2),
        )

    assert admin_topic is not None


@pytest.mark.asyncio
async def test_group_deletion_cascades_routing_dependencies(
    session_factory,
    make_channel,
    make_grouped_news,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=950008,
            tg_channel_id=-100950000008,
        )
        owner_id = channel.created_by_client_id
        topic_id = await repos.create_custom_topic(
            session,
            **_topic_kwargs(channel, owner_id),
        )
        group = await make_grouped_news(session, title="Cascade event")
        broad_topic_id = await session.scalar(
            select(m.Topic.id).where(m.Topic.code == "russia")
        )
        assert broad_topic_id is not None
        await repos.insert_grouped_news_topics(
            session,
            group.id,
            [broad_topic_id],
        )
        await repos.upsert_grouped_news_custom_topics(
            session,
            [
                {
                    "grouped_news_id": group.id,
                    "custom_topic_id": topic_id,
                    "relevance": "exact",
                    "confidence": "high",
                    "reason": "cascade",
                    "matcher": "llm",
                    "topic_version": 1,
                    "matcher_version": "llm_v1",
                    "decided_at": None,
                }
            ],
        )
        await session.commit()

        assert await repos.delete_grouped_news_by_ids(
            session,
            [group.id],
        ) == 1
        await session.commit()

        broad_count = await session.scalar(
            select(func.count(m.GroupedNewsTopic.id))
        )
        decision_count = await session.scalar(
            select(func.count(m.GroupedNewsCustomTopic.id))
        )

    assert broad_count == 0
    assert decision_count == 0


@pytest.mark.asyncio
async def test_only_active_topics_are_available_for_routing(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=950007,
            tg_channel_id=-100950000007,
        )
        owner_id = channel.created_by_client_id
        first_id = await repos.create_custom_topic(
            session,
            **_topic_kwargs(channel, owner_id, 1),
        )
        second_id = await repos.create_custom_topic(
            session,
            **_topic_kwargs(channel, owner_id, 2),
        )
        await repos.set_custom_topic_status(session, first_id, "active")
        await repos.set_custom_topic_status(session, second_id, "paused")
        await session.commit()

        active = await repos.list_active_custom_topics(
            session,
            channel.id,
        )

    assert [topic.id for topic in active] == [first_id]


@pytest.mark.asyncio
async def test_update_pause_and_version_bump(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=950006,
            tg_channel_id=-100950000006,
        )
        owner_id = channel.created_by_client_id
        topic_id = await repos.create_custom_topic(
            session,
            **_topic_kwargs(channel, owner_id),
        )
        await session.commit()

        updated = await repos.update_custom_topic(
            session,
            topic_id,
            description="Новое подробное описание темы",
        )
        await session.commit()
        assert updated is not None
        assert updated.version == 2

        updated = await repos.update_custom_topic(
            session,
            topic_id,
            strictness="wider",
        )
        await session.commit()
        assert updated is not None
        assert updated.version == 3

        assert await repos.set_custom_topic_status(
            session,
            topic_id,
            "paused",
        )
        await session.commit()
        paused = await repos.get_custom_topic(session, topic_id)

    assert paused is not None
    assert paused.status == "paused"
    assert paused.version == 3

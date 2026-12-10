import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.engine import make_url

# Ensure bot.main imports use a synthetic token in tests, never a production token.
os.environ["BOT_TOKEN"] = "123456789:" + "A" * 35

try:
    from config import settings

    _db_name = make_url(settings.mysql_dsn).database
except Exception:
    _db_name = None

if not _db_name or not _db_name.endswith("_test"):
    pytest.exit("REFUSE: не тестовая БД")

from db import models as m
from db.repos import (
    add_member,
    bind_channel,
    insert_grouped_news,
    insert_grouped_news_topics,
    save_settings,
    set_member_flags,
    upsert_client,
)
from db.session import make_engine, make_session_factory
from tests.fakes import MockLLMClient
from scripts.seed_data import seed_source_topic_rubrics, seed_sources, seed_topics
from scripts.seed_prompt_blocks import seed_prompt_blocks


@pytest_asyncio.fixture
async def engine():
    test_engine = make_engine()
    try:
        yield test_engine
    finally:
        await test_engine.dispose()


@pytest_asyncio.fixture
async def session_factory(engine):
    return make_session_factory(engine)


@pytest_asyncio.fixture(autouse=True)
async def reset_test_database(session_factory):
    async with session_factory() as session:
        # Remove dependants before their referenced rows; include notification_log,
        # which is intentionally not part of the minimal test seed.
        for table in (
            m.CustomTopicFeedback,
            m.GroupedNewsCustomTopic,
            m.GroupedNewsTopic,
            m.CustomTopicTopic,
            m.CustomTopic,
            m.EventHistory,
            m.ChannelSource,
            m.TelegramSource,
            m.SourceTopicRubric,
            m.ImageCache,
            m.NotificationLog,
            m.LlmUsage,
            m.ConsumptionJournal,
            m.DraftPreview,
            m.Publication,
            m.Draft,
            m.ChannelInvite,
            m.ChannelMember,
            m.ChannelTopic,
            m.ChannelSetting,
            m.PromptBlock,
            m.ClientPreference,
            m.Job,
            m.Channel,
            m.Client,
            m.NewsSeen,
            m.NewsItem,
            m.GroupedNewsSource,
            m.GroupedNews,
        ):
            await session.execute(delete(table))
        await seed_sources(session)
        await seed_topics(session)
        await seed_source_topic_rubrics(session)
        await seed_prompt_blocks(session)
        await session.commit()


@pytest.fixture
def make_client():
    async def factory(session, *, tg_user_id=700001, tg_chat_id=None, **kwargs):
        return await upsert_client(
            session,
            tg_user_id=tg_user_id,
            tg_chat_id=tg_chat_id if tg_chat_id is not None else tg_user_id,
            **kwargs,
        )

    return factory


@pytest.fixture
def make_channel(make_client):
    async def factory(
        session,
        *,
        owner_client_id=None,
        tg_user_id=700001,
        tg_channel_id=-100700000001,
        title="Test channel",
        username="test_channel",
        drafts_limit=50,
        mode="manual",
    ):
        if owner_client_id is None:
            owner_client_id = await make_client(session, tg_user_id=tg_user_id)
        channel_id = await bind_channel(
            session,
            client_id=owner_client_id,
            tg_channel_id=tg_channel_id,
            title=title,
            username=username,
        )
        await save_settings(
            session,
            channel_id,
            drafts_limit=drafts_limit,
            mode=mode,
        )
        return await session.get(m.Channel, channel_id)

    return factory


@pytest.fixture
def make_membership():
    async def factory(
        session,
        channel_id,
        client_id,
        *,
        role="admin",
        notify_approvals=1,
        notify_publications=1,
        invited_by=None,
    ):
        await add_member(
            session,
            channel_id,
            client_id,
            role=role,
            invited_by=invited_by,
        )
        await set_member_flags(
            session,
            channel_id,
            client_id,
            notify_approvals=notify_approvals,
            notify_publications=notify_publications,
        )
        return await session.scalar(
            select(m.ChannelMember).where(
                m.ChannelMember.channel_id == channel_id,
                m.ChannelMember.client_id == client_id,
            )
        )

    return factory


@pytest.fixture
def make_grouped_news():
    async def factory(
        session,
        *,
        topic_code="russia",
        title="Test grouped news",
        fingerprint=None,
    ):
        import uuid

        grouped_news_id = await insert_grouped_news(
            session,
            topic_code=topic_code,
            fingerprint=fingerprint or uuid.uuid4().hex + uuid.uuid4().hex,
            title=title,
        )
        assert grouped_news_id is not None
        if topic_code != "all":
            topic_id = await session.scalar(
                select(m.Topic.id).where(m.Topic.code == topic_code)
            )
            if topic_id is not None:
                await insert_grouped_news_topics(
                    session,
                    grouped_news_id,
                    [topic_id],
                )
        return await session.get(m.GroupedNews, grouped_news_id)

    return factory


@pytest.fixture
def make_draft():
    async def factory(
        session,
        channel_id,
        *,
        grouped_news_id=None,
        text="Test draft",
        status="pending",
        source="generated",
        created_by_client_id=None,
    ):
        from db.repos import create_draft, set_draft_status

        draft_id = await create_draft(
            session,
            channel_id,
            grouped_news_id,
            text,
            source=source,
            created_by_client_id=created_by_client_id,
        )
        if status != "pending":
            await set_draft_status(session, draft_id, status)
        return await session.get(m.Draft, draft_id)

    return factory


@pytest.fixture
def mock_bot():
    counter = 0

    async def next_message(*args, **kwargs):
        nonlocal counter
        counter += 1
        return SimpleNamespace(message_id=counter)

    async def next_media_group(*args, **kwargs):
        nonlocal counter
        media = kwargs.get("media", [])
        result = []
        for _ in media:
            counter += 1
            result.append(SimpleNamespace(message_id=counter))
        return result

    bot = AsyncMock()
    bot.send_message = AsyncMock(side_effect=next_message)
    bot.send_photo = AsyncMock(side_effect=next_message)
    bot.send_media_group = AsyncMock(side_effect=next_media_group)
    bot.edit_message_reply_markup = AsyncMock(return_value=None)
    bot.edit_reply_markup = bot.edit_message_reply_markup
    bot.edit_message_text = AsyncMock(return_value=None)
    return bot


@pytest_asyncio.fixture
async def mock_ctx(session_factory, mock_bot):
    redis = AsyncMock()
    redis.enqueue_job = AsyncMock(return_value=None)
    return {
        "session_factory": session_factory,
        "bot": mock_bot,
        "llm": MockLLMClient(),
        "redis": redis,
    }


@pytest.fixture
def lenta_fixture():
    path = Path(__file__).parent / "fixtures" / "lenta.json"
    if not path.exists():
        pytest.skip("tests/fixtures/lenta.json отсутствует")
    return json.loads(path.read_text(encoding="utf-8"))

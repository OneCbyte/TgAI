import re
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select
from unittest.mock import ANY, AsyncMock

from bot.render import (
    preview_text,
    render_post_html,
    to_plain,
    trim_plain,
    utf16_len,
)
from db import models as m
from db import repos
from worker.generation import (
    generate_for_channel,
    generate_now,
    tick_generator,
)


async def _lenta_source_id(session) -> int:
    source_id = await session.scalar(
        select(m.Source.id).where(m.Source.code == "lenta")
    )
    assert source_id is not None
    return source_id


def test_to_plain_strips_markdown_and_headers():
    assert to_plain("**bold** text") == "bold text"
    assert to_plain("# header") == "header"
    assert to_plain("###\ttitle\nbody") == "title\nbody"
    assert to_plain("a\r\nb") == "a\nb"


def test_trim_plain_cuts_on_words_and_counts_utf16():
    # emoji counts as 2 UTF-16 code units
    assert utf16_len("😀") == 2
    assert utf16_len("ab") == 2

    text = "one two three four"
    result = trim_plain(text, limit=10)
    # limit 10 minus ellipsis (1) -> content_limit 9
    assert result == "one two…"

    assert trim_plain("short", limit=100) == "short"
    assert trim_plain("anything", limit=0) == ""


def test_render_post_html_order_trim_escape_link():
    rendered = render_post_html("H&M < 100", None, limit=4096)
    assert rendered == "H&amp;M &lt; 100"

    linked = render_post_html("text", "https://x.com/?a=1&b=2", limit=4096)
    assert 'href="https://x.com/?a=1&amp;b=2"' in linked
    assert "Источник" in linked
    assert linked.endswith("</a>")


def test_render_post_html_keeps_escaped_text_within_limit():
    rendered = render_post_html("&" * 3000, None, limit=4096)
    assert utf16_len(rendered) <= 4096
    assert "&amp;" in rendered

    preview = preview_text("<" * 3000, 1, limit=4096)
    assert utf16_len(preview) <= 4096
    assert "&lt;" in preview


def test_render_source_links_single_and_multiple():
    single = render_post_html(
        "text",
        source_links=[{"source_name": "Lenta.ru", "url": "https://lenta.ru/1"}],
        limit=4096,
    )
    assert '<a href="https://lenta.ru/1">Lenta.ru</a>' in single
    assert "и ещё" not in single
    visible = re.sub(r"<[^>]+>", "", single)
    assert "https://lenta.ru/1" not in visible
    assert " — " not in visible

    multiple = render_post_html(
        "text",
        source_links=[
            {"source_name": "Lenta.ru", "url": "https://lenta.ru/1"},
            {"source_name": "РБК", "url": "https://rbc.ru/2"},
            {"source_name": "Третий", "url": None},
        ],
        limit=4096,
    )
    assert '<a href="https://lenta.ru/1">Lenta.ru</a>' in multiple
    assert "и ещё 2" in multiple
    assert "rbc.ru" not in multiple


def test_preview_text_includes_source_links():
    preview = preview_text(
        "post",
        1,
        source_links=[
            {"source_name": "Lenta.ru", "url": "https://lenta.ru/1"},
            {"source_name": "РБК", "url": None},
        ],
    )
    assert (
        'Источник: <a href="https://lenta.ru/1">Lenta.ru</a> и ещё 1'
        in preview
    )
    assert " — " not in preview


@pytest.mark.asyncio
async def test_generate_for_channel_no_grouped_news_skips_llm(
    session_factory, make_channel, mock_bot
):
    llm = AsyncMock()
    llm.chat = AsyncMock(return_value="post")
    async with session_factory() as session:
        channel = await make_channel(session, tg_user_id=820001, tg_channel_id=-100820000001)
        await session.commit()
        channel_id = channel.id

    ctx = {
        "session_factory": session_factory,
        "bot": mock_bot,
        "llm": llm,
        "redis": AsyncMock(),
    }
    info = {
        "channel_id": channel_id,
        "generate_interval_sec": 900,
        "mode": "manual",
    }
    await generate_for_channel(ctx, info)
    assert llm.chat.call_count == 0


@pytest.mark.asyncio
async def test_generate_for_channel_does_not_skip_due_to_pending_queue(
    session_factory,
    make_channel,
    make_draft,
    make_grouped_news,
    mock_bot,
):
    llm = AsyncMock()
    llm.chat = AsyncMock(return_value="post")
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=820002,
            tg_channel_id=-100820000002,
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        await make_draft(session, channel.id, text="already pending")
        group = await make_grouped_news(
            session,
            title="Queue does not block generation",
        )
        await repos.insert_grouped_news_source_data(
            session,
            grouped_news_id=group.id,
            news_item_id=None,
            source_id=await _lenta_source_id(session),
            source_name="Lenta.ru",
            title="Source title",
            body="Source body",
            url="https://example.test/queue",
            published_at=None,
            position=0,
        )
        await session.commit()
        channel_id = channel.id

    ctx = {
        "session_factory": session_factory,
        "bot": mock_bot,
        "llm": llm,
        "redis": AsyncMock(),
    }
    info = {
        "channel_id": channel_id,
        "generate_interval_sec": 900,
        "mode": "manual",
    }
    await generate_for_channel(ctx, info)

    assert llm.chat.call_count == 1
    async with session_factory() as session:
        assert await repos.count_pending_drafts(session, channel_id) == 2


@pytest.mark.asyncio
async def test_generate_for_channel_auto_creates_approved_draft(
    session_factory, make_channel, make_grouped_news, mock_bot
):
    llm = AsyncMock()
    llm.chat = AsyncMock(return_value="generated post")
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=820003, tg_channel_id=-100820000003, mode="auto"
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        group = await make_grouped_news(session, title="Group title")
        await repos.insert_grouped_news_source_data(
            session,
            grouped_news_id=group.id,
            news_item_id=None,
            source_id=await _lenta_source_id(session),
            source_name="Lenta.ru",
            title="Source title",
            body="Source body",
            url="https://example.test/news",
            published_at=None,
            position=0,
        )
        await session.commit()
        channel_id = channel.id

    redis = AsyncMock()
    redis.enqueue_job = AsyncMock(return_value=None)
    ctx = {
        "session_factory": session_factory,
        "bot": mock_bot,
        "llm": llm,
        "redis": redis,
    }
    info = {
        "channel_id": channel_id,
        "generate_interval_sec": 900,
        "generate_batch_size": 5,
        "mode": "auto",
        "show_source_links": 1,
    }
    await generate_for_channel(ctx, info)

    assert llm.chat.call_count == 1
    user_message = llm.chat.await_args.args[0][1]["content"]
    assert "Group title" in user_message
    assert "Source title" in user_message
    assert "Source body" in user_message
    assert "Lenta.ru" not in user_message
    assert "https://example.test/news" not in user_message
    redis.enqueue_job.assert_awaited_once_with("publish_draft", ANY)
    draft_id = redis.enqueue_job.await_args.args[1]
    async with session_factory() as session:
        draft = await repos.get_draft(session, draft_id)
    assert draft.source_links == [
        {"source_name": "Lenta.ru", "url": "https://example.test/news"}
    ]
    assert draft.generation_meta["style"]["code"] == "news"
    assert draft.generation_meta["emotion"] is None


@pytest.mark.asyncio
async def test_generate_for_channel_auto_with_bare_url_goes_to_manual_review(
    session_factory,
    make_channel,
    make_grouped_news,
    mock_bot,
):
    llm = AsyncMock()
    llm.chat = AsyncMock(
        return_value="Подробности: example.com/news",
    )
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=820011,
            tg_channel_id=-100820000011,
            mode="auto",
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        group = await make_grouped_news(session, title="Group with link")
        await repos.insert_grouped_news_source_data(
            session,
            grouped_news_id=group.id,
            news_item_id=None,
            source_id=await _lenta_source_id(session),
            source_name="Lenta.ru",
            title="Source title",
            body="Source body",
            url="https://example.test/news",
            published_at=None,
            position=0,
        )
        await session.commit()
        channel_id = channel.id
        group_id = group.id

    redis = AsyncMock()
    ctx = {
        "session_factory": session_factory,
        "bot": mock_bot,
        "llm": llm,
        "redis": redis,
    }
    info = {
        "channel_id": channel_id,
        "generate_interval_sec": 900,
        "generate_batch_size": 5,
        "mode": "auto",
    }
    await generate_for_channel(ctx, info)

    redis.enqueue_job.assert_not_awaited()
    mock_bot.send_message.assert_awaited()
    async with session_factory() as session:
        draft = await session.scalar(
            select(m.Draft).where(m.Draft.channel_id == channel_id)
        )
        consumption = await session.scalar(
            select(m.ConsumptionJournal).where(
                m.ConsumptionJournal.channel_id == channel_id,
                m.ConsumptionJournal.grouped_news_id == group_id,
            )
        )
        assert draft is not None
        assert draft.status == "pending"
        assert not draft.generation_meta.get("auto_approved")
        assert consumption is not None
        assert consumption.kind == "draft"


@pytest.mark.asyncio
async def test_generate_for_channel_auto_empty_response_keeps_group_fresh(
    session_factory,
    make_channel,
    make_grouped_news,
    mock_bot,
):
    llm = AsyncMock()
    llm.chat = AsyncMock(return_value="   ")
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=820012,
            tg_channel_id=-100820000012,
            mode="auto",
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        group = await make_grouped_news(session, title="Empty response")
        await repos.insert_grouped_news_source_data(
            session,
            grouped_news_id=group.id,
            news_item_id=None,
            source_id=await _lenta_source_id(session),
            source_name="Lenta.ru",
            title="Source title",
            body="Source body",
            url="https://example.test/news",
            published_at=None,
            position=0,
        )
        await repos.upsert_job(session, channel.id, status="scheduled")
        await session.commit()
        channel_id = channel.id
        group_id = group.id

    ctx = {
        "session_factory": session_factory,
        "bot": mock_bot,
        "llm": llm,
        "redis": AsyncMock(),
    }
    await tick_generator(ctx)

    async with session_factory() as session:
        draft_count = await session.scalar(
            select(func.count(m.Draft.id)).where(
                m.Draft.channel_id == channel_id
            )
        )
        consumption_count = await session.scalar(
            select(func.count(m.ConsumptionJournal.id)).where(
                m.ConsumptionJournal.channel_id == channel_id
            )
        )
        group_status = await session.scalar(
            select(m.GroupedNews.status).where(
                m.GroupedNews.id == group_id
            )
        )
        job = await session.scalar(
            select(m.Job).where(m.Job.channel_id == channel_id)
        )

    assert draft_count == 0
    assert consumption_count == 0
    assert group_status == "fresh"
    assert job is not None
    assert job.consecutive_failures == 1
    assert "empty" in (job.last_error or "").lower()



@pytest.mark.asyncio
async def test_generate_for_channel_uses_persona_block(
    session_factory,
    make_channel,
    make_grouped_news,
    mock_bot,
):
    llm = AsyncMock()
    llm.model = "test-model"
    llm.chat = AsyncMock(return_value="generated post")
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=820005,
            tg_channel_id=-100820000005,
            mode="auto",
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        persona = await repos.get_prompt_block_by_code(
            session,
            "persona",
            "correspondent",
        )
        assert persona is not None
        await repos.set_channel_prompt_block(
            session,
            channel.id,
            "persona",
            persona.id,
        )
        group = await make_grouped_news(session, title="Group title")
        await repos.insert_grouped_news_source_data(
            session,
            grouped_news_id=group.id,
            news_item_id=None,
            source_id=await _lenta_source_id(session),
            source_name="Lenta.ru",
            title="Source title",
            body="Source body",
            url="https://example.test/news",
            published_at=None,
            position=0,
        )
        await session.commit()
        channel_id = channel.id
        persona_body = persona.body

    ctx = {
        "session_factory": session_factory,
        "bot": mock_bot,
        "llm": llm,
        "redis": AsyncMock(),
    }
    info = {
        "channel_id": channel_id,
        "generate_interval_sec": 900,
        "generate_batch_size": 1,
        "mode": "auto",
    }
    await generate_for_channel(ctx, info)

    system = llm.chat.await_args.args[0][0]["content"]
    assert persona_body in system
    draft_id = ctx["redis"].enqueue_job.await_args.args[1]
    async with session_factory() as session:
        draft = await repos.get_draft(session, draft_id)
    assert draft.generation_meta["persona"]["code"] == "correspondent"
    assert draft.generation_meta["model"] == "test-model"


@pytest.mark.asyncio
async def test_generate_for_channel_manual_batch_creates_five_drafts(
    session_factory,
    make_channel,
    make_grouped_news,
    mock_bot,
):
    llm = AsyncMock()
    llm.chat = AsyncMock(return_value="generated post")
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=820004,
            tg_channel_id=-100820000004,
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        for index in range(5):
            group = await make_grouped_news(
                session,
                title=f"Group {index}",
            )
            await repos.insert_grouped_news_source_data(
                session,
                grouped_news_id=group.id,
                news_item_id=None,
                source_id=await _lenta_source_id(session),
                source_name="Lenta.ru",
                title=f"Source {index}",
                body=f"Body {index}",
                url=f"https://example.test/{index}",
                published_at=None,
                position=0,
            )
        await session.commit()
        channel_id = channel.id

    redis = AsyncMock()
    ctx = {
        "session_factory": session_factory,
        "bot": mock_bot,
        "llm": llm,
        "redis": redis,
    }
    info = {
        "channel_id": channel_id,
        "generate_interval_sec": 120,
        "generate_batch_size": 5,
        "mode": "manual",
    }
    await generate_for_channel(ctx, info)

    async with session_factory() as session:
        pending = await repos.count_pending_drafts(session, channel_id)
    assert llm.chat.call_count == 5
    assert pending == 5
    assert mock_bot.send_message.await_count == 5
    redis.enqueue_job.assert_not_awaited()


@pytest.mark.asyncio
async def test_auto_mode_uses_generate_batch_size(
    session_factory,
    make_channel,
    make_grouped_news,
    mock_bot,
):
    llm = AsyncMock()
    llm.chat = AsyncMock(return_value="generated post")
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=820013,
            tg_channel_id=-100820000013,
            mode="auto",
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        for index in range(3):
            group = await make_grouped_news(
                session,
                title=f"Auto batch group {index}",
            )
            await repos.insert_grouped_news_source_data(
                session,
                grouped_news_id=group.id,
                news_item_id=None,
                source_id=await _lenta_source_id(session),
                source_name="Lenta.ru",
                title=f"Source {index}",
                body=f"Body {index}",
                url=f"https://example.test/auto-batch/{index}",
                published_at=None,
                position=0,
            )
        await session.commit()
        channel_id = channel.id

    redis = AsyncMock()
    ctx = {
        "session_factory": session_factory,
        "bot": mock_bot,
        "llm": llm,
        "redis": redis,
    }
    info = {
        "channel_id": channel_id,
        "generate_interval_sec": 900,
        "generate_batch_size": 3,
        "mode": "auto",
    }
    await generate_for_channel(ctx, info)

    assert llm.chat.call_count == 3
    assert redis.enqueue_job.await_count == 3
    async with session_factory() as session:
        drafts = list(
            await session.scalars(
                select(m.Draft).where(m.Draft.channel_id == channel_id)
            )
        )
    assert len(drafts) == 3
    assert {draft.status for draft in drafts} == {"approved"}


@pytest.mark.asyncio
async def test_generate_now_manual_respects_preview_policy(
    session_factory,
    make_channel,
    make_grouped_news,
    mock_bot,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=820014,
            tg_channel_id=-100820000014,
            mode="manual",
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        group = await make_grouped_news(session, title="Manual generate now")
        await repos.insert_grouped_news_source_data(
            session,
            grouped_news_id=group.id,
            news_item_id=None,
            source_id=await _lenta_source_id(session),
            source_name="Lenta.ru",
            title="Source title",
            body="Source body",
            url="https://example.test/generate-now-manual",
            published_at=None,
            position=0,
        )
        await session.commit()
        channel_id = channel.id

    llm = AsyncMock()
    llm.chat = AsyncMock(return_value="generated post")
    redis = AsyncMock()
    ctx = {
        "session_factory": session_factory,
        "bot": mock_bot,
        "llm": llm,
        "redis": redis,
    }

    await generate_now(ctx, channel_id, None)

    async with session_factory() as session:
        drafts = list(
            await session.scalars(
                select(m.Draft).where(m.Draft.channel_id == channel_id)
            )
        )
    assert len(drafts) == 1
    assert drafts[0].status == "pending"
    assert not drafts[0].generation_meta.get("auto_approved")
    redis.enqueue_job.assert_not_awaited()
    mock_bot.send_message.assert_awaited()


@pytest.mark.asyncio
async def test_generate_now_auto_respects_publish_policy(
    session_factory,
    make_channel,
    make_grouped_news,
    mock_bot,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=820015,
            tg_channel_id=-100820000015,
            mode="auto",
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        group = await make_grouped_news(session, title="Auto generate now")
        await repos.insert_grouped_news_source_data(
            session,
            grouped_news_id=group.id,
            news_item_id=None,
            source_id=await _lenta_source_id(session),
            source_name="Lenta.ru",
            title="Source title",
            body="Source body",
            url="https://example.test/generate-now-auto",
            published_at=None,
            position=0,
        )
        await session.commit()
        channel_id = channel.id

    llm = AsyncMock()
    llm.chat = AsyncMock(return_value="generated post")
    redis = AsyncMock()
    ctx = {
        "session_factory": session_factory,
        "bot": mock_bot,
        "llm": llm,
        "redis": redis,
    }

    await generate_now(ctx, channel_id, None)

    async with session_factory() as session:
        drafts = list(
            await session.scalars(
                select(m.Draft).where(m.Draft.channel_id == channel_id)
            )
        )
    assert len(drafts) == 1
    assert drafts[0].status == "approved"
    assert drafts[0].generation_meta.get("auto_approved")
    redis.enqueue_job.assert_awaited_once_with(
        "publish_draft",
        drafts[0].id,
    )
    mock_bot.send_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_generate_for_channel_ignores_group_without_visible_sources(
    session_factory, make_channel, make_grouped_news, mock_bot
):
    llm = AsyncMock()
    llm.chat = AsyncMock(return_value="post")
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=820006, tg_channel_id=-100820000006
        )
        await repos.set_channel_topics(session, channel.id, ["russia"])
        group = await make_grouped_news(session, title="No sources")
        await session.commit()
        channel_id = channel.id
        group_id = group.id

    ctx = {
        "session_factory": session_factory,
        "bot": mock_bot,
        "llm": llm,
        "redis": AsyncMock(),
    }
    info = {
        "channel_id": channel_id,
        "generate_interval_sec": 900,
        "mode": "manual",
    }
    await generate_for_channel(ctx, info)

    llm.chat.assert_not_awaited()
    async with session_factory() as session:
        consumption = await session.scalar(
            select(m.ConsumptionJournal).where(
                m.ConsumptionJournal.channel_id == channel_id,
                m.ConsumptionJournal.grouped_news_id == group_id,
            )
        )
    assert consumption is None


@pytest.mark.asyncio
async def test_generate_now_ignores_pending_queue(
    session_factory,
    monkeypatch,
):
    monkeypatch.setattr(
        repos,
        "get_channel_generation_info",
        AsyncMock(return_value={"channel_id": 1}),
    )
    monkeypatch.setattr(
        repos,
        "count_fresh_grouped_news_for_channel",
        AsyncMock(return_value=1),
    )
    generate = AsyncMock(return_value=1)
    monkeypatch.setattr(
        "worker.generation.generate_for_channel",
        generate,
    )

    await generate_now(
        {
            "session_factory": session_factory,
            "bot": SimpleNamespace(),
        },
        1,
        None,
    )

    generate.assert_awaited_once()
    assert generate.await_args.args[1]["force"] is True


@pytest.mark.asyncio
async def test_generate_now_notifies_when_queue_is_empty(
    session_factory,
    monkeypatch,
):
    monkeypatch.setattr(
        repos,
        "get_channel_generation_info",
        AsyncMock(return_value={}),
    )
    monkeypatch.setattr(
        repos,
        "count_fresh_grouped_news_for_channel",
        AsyncMock(return_value=0),
    )
    notify = AsyncMock(return_value=True)
    monkeypatch.setattr("worker.generation.notify_chat", notify)

    await generate_now(
        {
            "session_factory": session_factory,
            "bot": SimpleNamespace(),
        },
        1,
        2,
    )

    notify.assert_awaited_once()
    assert "Нет свежих новостей" in notify.await_args.args[2]

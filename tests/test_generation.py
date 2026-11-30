import pytest
from unittest.mock import ANY, AsyncMock

from bot.render import render_post_html, to_plain, trim_plain, utf16_len
from db import repos
from worker.generation import generate_for_channel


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
        "drafts_limit": 10,
        "mode": "manual",
    }
    await generate_for_channel(ctx, info)
    assert llm.chat.call_count == 0


@pytest.mark.asyncio
async def test_generate_for_channel_full_queue_skips_llm(
    session_factory, make_channel, make_draft, mock_bot
):
    llm = AsyncMock()
    llm.chat = AsyncMock(return_value="post")
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=820002, tg_channel_id=-100820000002, drafts_limit=1
        )
        await make_draft(session, channel.id, text="already pending")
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
        "drafts_limit": 1,
        "mode": "manual",
    }
    await generate_for_channel(ctx, info)
    assert llm.chat.call_count == 0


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
        await make_grouped_news(session)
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
        "drafts_limit": 10,
        "mode": "auto",
    }
    await generate_for_channel(ctx, info)

    assert llm.chat.call_count == 1
    redis.enqueue_job.assert_awaited_once_with("publish_draft", ANY)

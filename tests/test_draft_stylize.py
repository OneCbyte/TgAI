from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select

from bot import handlers_drafts
from bot.keyboards_draft import draft_keyboard
from db import models as m
from db import repos


class FakeStylizeLLM:
    model = "test-model"

    def __init__(self, reply: str = "STYLIZED TEXT") -> None:
        self.reply = reply
        self.messages = []

    async def chat(self, messages, **kwargs):
        self.messages = messages
        return self.reply


def test_manual_stylize_client_never_falls_back_to_mock(monkeypatch):
    monkeypatch.setattr(
        handlers_drafts.settings,
        "deepseek_generator_api_key",
        "test-key",
    )
    monkeypatch.setattr(
        handlers_drafts.settings,
        "deepseek_api_key",
        "",
    )

    client = handlers_drafts._make_llm_client()

    assert client.__class__.__name__ == "DeepSeekClient"
    assert client.api_key == "test-key"


def test_manual_stylize_client_requires_api_key(monkeypatch):
    monkeypatch.setattr(
        handlers_drafts.settings,
        "deepseek_generator_api_key",
        "",
    )
    monkeypatch.setattr(
        handlers_drafts.settings,
        "deepseek_api_key",
        "",
    )

    with pytest.raises(RuntimeError, match="DEEPSEEK_GENERATOR_API_KEY"):
        handlers_drafts._make_llm_client()


def _callback(data: str, user_id: int):
    return SimpleNamespace(
        data=data,
        from_user=SimpleNamespace(id=user_id, username=None, first_name="A"),
        message=SimpleNamespace(
            chat=SimpleNamespace(id=user_id),
            answer=AsyncMock(),
        ),
        answer=AsyncMock(),
    )


def test_stylize_button_only_for_manual_drafts():
    manual = draft_keyboard(1, allow_stylize=True)
    generated = draft_keyboard(1)
    manual_callbacks = [
        button.callback_data
        for row in manual.inline_keyboard
        for button in row
    ]
    generated_callbacks = [
        button.callback_data
        for row in generated.inline_keyboard
        for button in row
    ]
    assert "draft:stylize:1" in manual_callbacks
    assert "draft:stylize:1" not in generated_callbacks


@pytest.mark.asyncio
async def test_manual_draft_stylize_creates_group_and_updates_draft(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 970001
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100970000001,
        )
        draft_id = await repos.create_draft(
            session,
            channel.id,
            None,
            "Ручной текст для стилизации",
            source="manual",
        )
        persona = await repos.get_prompt_block_by_code(
            session,
            "persona",
            "zek",
        )
        assert persona is not None
        await repos.set_channel_prompt_block(
            session,
            channel.id,
            "persona",
            persona.id,
        )
        await session.commit()

    refresh = AsyncMock()
    fake_llm = FakeStylizeLLM()
    monkeypatch.setattr(handlers_drafts, "session_factory", session_factory)
    monkeypatch.setattr(
        handlers_drafts,
        "_make_llm_client",
        lambda: fake_llm,
    )
    monkeypatch.setattr(handlers_drafts, "refresh_draft_previews", refresh)

    callback = _callback(f"draft:stylize:{draft_id}", tg_user_id)
    await handlers_drafts.stylize_draft(callback, AsyncMock())

    async with session_factory() as session:
        draft = await repos.get_draft(session, draft_id)
        assert draft is not None
        group = await session.get(m.GroupedNews, draft.grouped_news_id)
        sources = await repos.get_grouped_news_sources(
            session,
            draft.grouped_news_id,
        )
        draft_text = draft.text
        draft_version = draft.version
        draft_meta = draft.generation_meta
        group_title = group.title if group is not None else None
        source_names = [source.source_name for source in sources]
        source_bodies = [source.body for source in sources]
        await session.commit()

    assert draft_text == "STYLIZED TEXT"
    assert draft_version == 2
    assert draft_meta["mode"] == "manual_stylize"
    assert draft_meta["model"] == "test-model"
    assert draft_meta["persona"]["code"] == "zek"
    assert "тюремного жаргона" in fake_llm.messages[0]["content"]
    assert group_title == "Ручной текст для стилизации"
    assert source_names == ["Ручной черновик"]
    assert source_bodies == ["Ручной текст для стилизации"]
    refresh.assert_awaited_once()
    callback.answer.assert_awaited_once_with("🎨 Стилизую…")


@pytest.mark.asyncio
async def test_manual_draft_stylize_reuses_group(
    session_factory,
    make_channel,
    monkeypatch,
):
    tg_user_id = 970002
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=tg_user_id,
            tg_channel_id=-100970000002,
        )
        draft_id = await repos.create_draft(
            session,
            channel.id,
            None,
            "Первый вариант",
            source="manual",
        )
        await session.commit()

    refresh = AsyncMock()
    monkeypatch.setattr(handlers_drafts, "session_factory", session_factory)
    monkeypatch.setattr(
        handlers_drafts,
        "_make_llm_client",
        lambda: FakeStylizeLLM("Второй вариант"),
    )
    monkeypatch.setattr(handlers_drafts, "refresh_draft_previews", refresh)

    callback = _callback(f"draft:stylize:{draft_id}", tg_user_id)
    await handlers_drafts.stylize_draft(callback, AsyncMock())
    await handlers_drafts.stylize_draft(callback, AsyncMock())

    async with session_factory() as session:
        draft = await repos.get_draft(session, draft_id)
        group_count = await session.scalar(
            select(func.count(m.GroupedNews.id)).where(
                m.GroupedNews.id == draft.grouped_news_id
            )
        )
        source_count = await session.scalar(
            select(func.count(m.GroupedNewsSource.id)).where(
                m.GroupedNewsSource.grouped_news_id == draft.grouped_news_id
            )
        )
        assert draft.text == "Второй вариант"
        await session.commit()

    assert group_count == 1
    assert source_count == 1

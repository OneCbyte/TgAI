from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest
from sqlalchemy import select

import redis_keys
from config import settings
from db import models as m
from contracts.interfaces import LLMClient, NewsParser, Split
from llm.mock import MockLLMClient
from notifications import notify_chat, notify_operator
from parsers.lenta import LentaParser
from parsers.rbc import RbcParser
from parsers.registry import PARSERS
from split.dev import DevSplit


def test_split_conforms_to_protocol():
    assert isinstance(DevSplit(None), Split)


def test_llm_client_conforms_to_protocol():
    assert isinstance(MockLLMClient(), LLMClient)


def test_lenta_parser_conforms_to_protocol():
    assert isinstance(LentaParser(), NewsParser)


def test_rbc_parser_conforms_to_protocol():
    assert isinstance(RbcParser(), NewsParser)


def test_parser_registry_contains_lenta():
    assert PARSERS["lenta"] is LentaParser


def test_parser_registry_contains_rbc():
    assert PARSERS["rbc"] is RbcParser


def test_redis_key_helpers():
    assert redis_keys.channel_lock(5) == "lock:channel:5"
    assert redis_keys.source_fetch_floor("lenta", "russia") == "fetch:lenta:russia"
    assert redis_keys.fsm_key(10, 20) == "fsm:10:20"
    assert redis_keys.DEEPSEEK_BREAKER == "ds:breaker"


@pytest.mark.asyncio
async def test_notify_operator_without_chat_id(monkeypatch):
    monkeypatch.setattr(settings, "operator_chat_id", None)
    bot = AsyncMock()

    sent = await notify_operator(bot, "incident")

    assert sent is False
    bot.send_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_notify_operator_sends_to_configured_chat(monkeypatch):
    monkeypatch.setattr(settings, "operator_chat_id", 12345)
    bot = AsyncMock()

    sent = await notify_operator(bot, "incident")

    assert sent is True
    bot.send_message.assert_awaited_once_with(12345, "incident")


@pytest.mark.asyncio
async def test_notify_chat_swallows_errors():
    bot = AsyncMock()
    bot.send_message = AsyncMock(side_effect=Exception("blocked"))

    sent = await notify_chat(bot, 1, "text")

    assert sent is False


@pytest.mark.asyncio
async def test_notify_chat_marks_blocked_on_chat_not_found(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=970001,
            tg_channel_id=-100970000001,
        )
        await session.commit()
        client_id = channel.created_by_client_id
        chat_id = 970001

    bot = AsyncMock()
    bot.send_message = AsyncMock(
        side_effect=TelegramBadRequest(None, "Bad Request: chat not found")
    )

    sent = await notify_chat(
        bot,
        chat_id,
        "text",
        session_factory=session_factory,
    )

    async with session_factory() as session:
        blocked = await session.scalar(
            select(m.Client.is_bot_blocked).where(m.Client.id == client_id)
        )

    assert sent is False
    assert blocked == 1

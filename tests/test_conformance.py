from unittest.mock import AsyncMock

import pytest

import redis_keys
from config import settings
from contracts.interfaces import LLMClient, NewsParser, Split
from llm.mock import MockLLMClient
from notifications import notify_chat, notify_operator
from parsers.lenta import LentaParser
from parsers.registry import PARSERS
from split.dev import DevSplit


def test_split_conforms_to_protocol():
    assert isinstance(DevSplit(None), Split)


def test_llm_client_conforms_to_protocol():
    assert isinstance(MockLLMClient(), LLMClient)


def test_lenta_parser_conforms_to_protocol():
    assert isinstance(LentaParser(), NewsParser)


def test_parser_registry_contains_lenta():
    assert PARSERS["lenta"] is LentaParser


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

from unittest.mock import AsyncMock

import pytest

from llm.deepseek import DeepSeekBalanceError, DeepSeekClient, DeepSeekError


@pytest.mark.asyncio
async def test_deepseek_returns_message_content(monkeypatch):
    client = DeepSeekClient(api_key="test-key")
    request = AsyncMock(
        return_value={
            "choices": [{"message": {"content": '{"groups": []}'}}],
        }
    )
    monkeypatch.setattr(client, "_request", request)

    content = await client.chat(
        [{"role": "user", "content": "test"}],
        json_mode=True,
    )

    assert content == '{"groups": []}'
    payload = request.await_args.args[0]
    assert payload["response_format"] == {"type": "json_object"}


@pytest.mark.asyncio
async def test_deepseek_requires_api_key():
    client = DeepSeekClient(api_key="")

    with pytest.raises(DeepSeekError):
        await client.chat([{"role": "user", "content": "test"}])


@pytest.mark.asyncio
async def test_deepseek_does_not_retry_balance_error(monkeypatch):
    client = DeepSeekClient(api_key="test-key")
    request = AsyncMock(side_effect=DeepSeekBalanceError("no money"))
    monkeypatch.setattr(client, "_request", request)

    with pytest.raises(DeepSeekBalanceError):
        await client.chat([{"role": "user", "content": "test"}])

    assert request.await_count == 1


@pytest.mark.asyncio
async def test_deepseek_does_not_retry_client_http_error(monkeypatch):
    client = DeepSeekClient(api_key="test-key")
    request = AsyncMock(
        side_effect=DeepSeekError("bad request", status=400)
    )
    monkeypatch.setattr(client, "_request", request)

    with pytest.raises(DeepSeekError):
        await client.chat([{"role": "user", "content": "test"}])

    assert request.await_count == 1


@pytest.mark.asyncio
async def test_deepseek_uses_constructor_timeout(monkeypatch):
    client = DeepSeekClient(api_key="test-key", timeout=42)
    request = AsyncMock(
        return_value={"choices": [{"message": {"content": "ok"}}]}
    )
    monkeypatch.setattr(client, "_request", request)

    assert await client.chat([{"role": "user", "content": "test"}]) == "ok"
    assert request.await_args.args[1] == 42

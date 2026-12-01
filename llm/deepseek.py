import asyncio
import logging

import aiohttp

from config import settings


logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
RETRY_BACKOFF_SEC = (1, 3, 5)


class DeepSeekError(RuntimeError):
    pass


class DeepSeekBalanceError(DeepSeekError):
    pass


class DeepSeekClient:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float = 60,
    ) -> None:
        self.api_key = (
            settings.deepseek_api_key if api_key is None else api_key
        )
        self.base_url = (base_url or settings.deepseek_base_url).rstrip("/")
        self.model = model or settings.deepseek_model
        self.timeout = timeout

    async def chat(
        self,
        messages: list[dict],
        *,
        json_mode: bool = False,
        timeout: float = 30,
    ) -> str:
        if not self.api_key:
            raise DeepSeekError("DEEPSEEK_API_KEY не задан")

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.2,
            "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        last_error: Exception | None = None
        for attempt in range(MAX_ATTEMPTS):
            try:
                data = await self._request(payload, timeout or self.timeout)
                choices = data.get("choices") or []
                if not choices:
                    raise DeepSeekError("DeepSeek response has no choices")
                content = choices[0].get("message", {}).get("content")
                if not isinstance(content, str) or not content.strip():
                    raise DeepSeekError("DeepSeek response is empty")
                return content
            except DeepSeekBalanceError:
                raise
            except (aiohttp.ClientError, asyncio.TimeoutError, DeepSeekError) as exc:
                last_error = exc
                if attempt >= MAX_ATTEMPTS - 1:
                    break
                status = getattr(exc, "status", None)
                if status == 429:
                    delay = getattr(exc, "retry_after", None) or RETRY_BACKOFF_SEC[
                        attempt
                    ]
                elif status is not None and status < 500:
                    break
                else:
                    delay = RETRY_BACKOFF_SEC[attempt]
                logger.warning(
                    "DeepSeek request failed, attempt %s/%s: %s",
                    attempt + 1,
                    MAX_ATTEMPTS,
                    exc,
                )
                await asyncio.sleep(delay)

        raise DeepSeekError(f"DeepSeek request failed: {last_error}") from last_error

    async def _request(self, payload: dict, timeout: float) -> dict:
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        client_timeout = aiohttp.ClientTimeout(total=timeout)
        async with aiohttp.ClientSession(timeout=client_timeout) as session:
            async with session.post(url, json=payload, headers=headers) as response:
                if response.status == 402:
                    raise DeepSeekBalanceError("DeepSeek: недостаточно средств (402)")
                if response.status == 429:
                    error = DeepSeekError("DeepSeek rate limit (429)")
                    error.status = 429  # type: ignore[attr-defined]
                    retry_after = response.headers.get("Retry-After")
                    if retry_after and retry_after.isdigit():
                        error.retry_after = int(retry_after)  # type: ignore[attr-defined]
                    raise error
                if response.status >= 500:
                    error = DeepSeekError(f"DeepSeek server error ({response.status})")
                    error.status = response.status  # type: ignore[attr-defined]
                    raise error
                if response.status >= 400:
                    body = await response.text()
                    raise DeepSeekError(
                        f"DeepSeek HTTP {response.status}: {body[:500]}"
                    )
                return await response.json()


__all__ = ["DeepSeekClient", "DeepSeekError", "DeepSeekBalanceError"]

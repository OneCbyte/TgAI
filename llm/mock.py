import logging
import re

from contracts.interfaces import LLMClient


logger = logging.getLogger(__name__)


class MockLLMClient(LLMClient):
    async def chat(
        self,
        messages: list[dict],
        *,
        json_mode: bool = False,
        timeout: float = 30,
    ) -> str:
        del json_mode, timeout

        user_message = next(
            (message.get("content", "") for message in reversed(messages)
             if message.get("role") == "user"),
            "",
        )
        match = re.search(
            r"(?:Событие|Заголовок новости):[ \t]*\r?\n?[ \t]*([^\r\n]*)",
            user_message,
        )
        event = match.group(1).strip() if match else user_message[:120]
        topic_match = re.search(r"Тема:[ \t]*([^\r\n]*)", user_message)
        topic = topic_match.group(1).strip() if topic_match else ""

        logger.debug("Mock LLM generated deterministic response")
        prefix = f"📰 {topic}: {event}" if topic else f"📰 {event}"
        return f"{prefix}\n\nКратко о главном. Подробности — в источнике."


__all__ = ["MockLLMClient"]

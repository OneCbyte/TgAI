from typing import Protocol


class LLMClient(Protocol):
    async def chat(
        self,
        messages: list[dict],
        *,
        json_mode: bool = False,
        timeout: float = 30,
    ) -> str: ...
    # messages — список {"role": ..., "content": ...}


class Split(Protocol):
    async def collect(self, topic_code: str) -> int: ...
    # Возвращает число новых новостей в буфере после этого цикла.

    async def cluster(self, topic_code: str) -> int: ...
    # Возвращает число созданных кластеров.


__all__ = ["LLMClient", "Split"]

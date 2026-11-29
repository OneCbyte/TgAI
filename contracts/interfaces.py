from typing import Protocol, runtime_checkable

from contracts.news import NewsItem


@runtime_checkable
class LLMClient(Protocol):
    async def chat(
        self,
        messages: list[dict],
        *,
        json_mode: bool = False,
        timeout: float = 30,
    ) -> str: ...
    # messages — список {"role": ..., "content": ...}


@runtime_checkable
class Split(Protocol):
    async def collect(self, topic_code: str) -> int: ...
    # Возвращает число новых новостей в буфере после этого цикла.

    async def cluster(self, topic_code: str) -> int: ...
    # Возвращает число созданных кластеров.


@runtime_checkable
class NewsParser(Protocol):
    async def get_news(
        self,
        topic_code: str,
        rubric_code: str = "0",
        size: int | None = None,
        query: str = "",
    ) -> list[NewsItem]: ...
    # rubric_code — код рубрики в терминах источника (Lenta: bloc).


__all__ = ["LLMClient", "Split", "NewsParser"]

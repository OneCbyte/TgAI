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
    async def collect(self, source_id: int) -> int: ...
    # Собирает один источник и возвращает число новых новостей.

    async def cluster(self) -> int: ...
    # Возвращает число созданных кластеров из глобального пула.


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

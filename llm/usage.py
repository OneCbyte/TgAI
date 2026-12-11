import contextlib
import logging
from contextvars import ContextVar
from typing import Awaitable, Callable


logger = logging.getLogger(__name__)

UsageRecorder = Callable[[dict], Awaitable[None]]

_usage_recorder: UsageRecorder | None = None
_current_channel_id: ContextVar[int | None] = ContextVar(
    "llm_usage_channel_id",
    default=None,
)
_current_purpose: ContextVar[str] = ContextVar(
    "llm_usage_purpose",
    default="generation",
)


def set_usage_recorder(recorder: UsageRecorder | None) -> None:
    global _usage_recorder
    _usage_recorder = recorder


def build_db_usage_recorder(session_factory) -> UsageRecorder:
    async def recorder(entry: dict) -> None:
        from db import repos

        async with session_factory() as session:
            await repos.record_llm_usage(session, **entry)
            await session.commit()

    return recorder


@contextlib.contextmanager
def usage_scope(
    *,
    channel_id: int | None = None,
    purpose: str | None = None,
):
    tokens = []
    if channel_id is not None:
        tokens.append(
            (_current_channel_id, _current_channel_id.set(channel_id))
        )
    if purpose is not None:
        tokens.append((_current_purpose, _current_purpose.set(purpose)))
    try:
        yield
    finally:
        for variable, token in reversed(tokens):
            variable.reset(token)


async def record_usage(model: str | None, usage: dict | None) -> None:
    recorder = _usage_recorder
    if recorder is None:
        return
    data = usage if isinstance(usage, dict) else {}
    entry = {
        "channel_id": _current_channel_id.get(),
        "purpose": _current_purpose.get(),
        "model": model,
        "prompt_tokens": int(data.get("prompt_tokens") or 0),
        "completion_tokens": int(data.get("completion_tokens") or 0),
        "total_tokens": int(data.get("total_tokens") or 0),
    }
    try:
        await recorder(entry)
    except Exception:
        logger.exception("Не удалось записать llm_usage")


__all__ = [
    "UsageRecorder",
    "build_db_usage_recorder",
    "record_usage",
    "set_usage_recorder",
    "usage_scope",
]

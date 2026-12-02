"""Redis key registry shared by bot, worker and teammate modules.

Keep this in sync with docs/REDIS_KEYS.md. Only keys listed here should be used
by application code; this avoids ad-hoc key names across modules.
"""

CHANNEL_LOCK = "lock:channel:{channel_id}"
TOPIC_LOCK = "lock:topic:{topic_code}"
SOURCE_FETCH_FLOOR = "fetch:{source}:{topic}"
DEEPSEEK_BREAKER = "ds:breaker"
FSM_PREFIX = "fsm:"


def channel_lock(channel_id: int) -> str:
    return CHANNEL_LOCK.format(channel_id=channel_id)


def topic_lock(topic_code: str) -> str:
    return TOPIC_LOCK.format(topic_code=topic_code)


def source_fetch_floor(source: str, topic: str) -> str:
    return SOURCE_FETCH_FLOOR.format(source=source, topic=topic)


def fsm_key(chat_id: int, user_id: int) -> str:
    return f"{FSM_PREFIX}{chat_id}:{user_id}"


__all__ = [
    "CHANNEL_LOCK",
    "TOPIC_LOCK",
    "SOURCE_FETCH_FLOOR",
    "DEEPSEEK_BREAKER",
    "FSM_PREFIX",
    "channel_lock",
    "topic_lock",
    "source_fetch_floor",
    "fsm_key",
]

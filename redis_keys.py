"""Redis key registry shared by bot, worker and teammate modules."""

CHANNEL_LOCK = "lock:channel:{channel_id}"
TOPIC_LOCK = "lock:topic:{topic_code}"
SOURCE_LOCK = "lock:source:{source_id}"


def channel_lock(channel_id: int) -> str:
    return CHANNEL_LOCK.format(channel_id=channel_id)


def topic_lock(topic_code: str) -> str:
    return TOPIC_LOCK.format(topic_code=topic_code)


def source_lock(source_id: int) -> str:
    return SOURCE_LOCK.format(source_id=source_id)


__all__ = [
    "CHANNEL_LOCK",
    "TOPIC_LOCK",
    "SOURCE_LOCK",
    "channel_lock",
    "topic_lock",
    "source_lock",
]

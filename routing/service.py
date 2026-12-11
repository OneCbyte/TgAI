from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Iterable

from db import repos
from db.repos_core import ROUTING_CANDIDATE_LIMIT
from db.session import utcnow
from gen.generate import load_prompt
from llm.usage import usage_scope
from redis_keys import routing_lock
from redis_lock import redis_lock
from routing.matcher import select_candidates, source_texts


logger = logging.getLogger(__name__)

ROUTING_MATCHER_VERSION = "llm_v1"
ROUTING_EVENT_LIMIT = 300
ROUTING_MAX_SNIPPETS = 5
ROUTING_MAX_SNIPPET_CHARS = 500
ROUTING_LOCK_TTL_SEC = 900

RELEVANCE_VALUES = frozenset({"exact", "related"})
CONFIDENCE_VALUES = frozenset({"high", "medium", "low"})


class RoutingValidationError(ValueError):
    pass


@dataclass(frozen=True)
class RoutingMatch:
    grouped_news_id: int
    custom_topic_id: int
    relevance: str
    confidence: str
    reason: str


def parse_routing_response(
    raw: str,
    candidate_pairs: set[tuple[int, int]],
) -> list[RoutingMatch]:
    """Validate the strict routing_v1 response contract."""

    data = _extract_json(raw)
    matches = data.get("matches")
    if not isinstance(matches, list):
        raise RoutingValidationError("matches must be a list")

    parsed: list[RoutingMatch] = []
    seen_pairs: set[tuple[int, int]] = set()
    for item in matches:
        if not isinstance(item, dict):
            raise RoutingValidationError("every match must be an object")

        grouped_news_id = item.get("grouped_news_id")
        custom_topic_id = item.get("custom_topic_id")
        if not _is_int(grouped_news_id) or not _is_int(custom_topic_id):
            raise RoutingValidationError(
                "grouped_news_id and custom_topic_id must be integers"
            )
        pair = (grouped_news_id, custom_topic_id)
        if pair not in candidate_pairs:
            raise RoutingValidationError(
                f"match is not an allowed candidate pair: {pair}"
            )
        if pair in seen_pairs:
            raise RoutingValidationError(
                f"duplicate candidate pair: {pair}"
            )
        seen_pairs.add(pair)

        relevance = item.get("relevance")
        confidence = item.get("confidence")
        reason = item.get("reason")
        if relevance not in RELEVANCE_VALUES:
            raise RoutingValidationError(
                f"invalid relevance: {relevance!r}"
            )
        if confidence not in CONFIDENCE_VALUES:
            raise RoutingValidationError(
                f"invalid confidence: {confidence!r}"
            )
        if not isinstance(reason, str) or not reason.strip():
            raise RoutingValidationError("reason must be a non-empty string")

        parsed.append(
            RoutingMatch(
                grouped_news_id=grouped_news_id,
                custom_topic_id=custom_topic_id,
                relevance=relevance,
                confidence=confidence,
                reason=reason.strip(),
            )
        )
    return parsed


def strictness_allows(
    strictness: str,
    relevance: str,
    confidence: str,
) -> bool:
    if relevance == "exact":
        if strictness == "narrower":
            return confidence == "high"
        return strictness in ("norm", "wider")
    if relevance == "related":
        if strictness == "wider":
            return True
        if strictness == "norm":
            return confidence == "high"
    return False


def filter_by_strictness(
    matches: Iterable[RoutingMatch],
    topics_by_id: dict[int, Any],
) -> list[RoutingMatch]:
    result: list[RoutingMatch] = []
    for match in matches:
        topic = topics_by_id.get(match.custom_topic_id)
        if topic is None:
            continue
        if strictness_allows(
            topic.strictness,
            match.relevance,
            match.confidence,
        ):
            result.append(match)
    return result


async def route_channel_topics(
    session_factory,
    llm_client,
    channel_id: int,
    *,
    max_events: int = ROUTING_EVENT_LIMIT,
    candidate_limit: int = ROUTING_CANDIDATE_LIMIT,
) -> int:
    """Route fresh events of one channel through lexical + LLM verification."""

    async with session_factory() as session:
        topics = await repos.list_active_custom_topics(session, channel_id)
        if not topics:
            return 0
        events = await repos.get_recent_grouped_news(
            session,
            limit=max_events,
        )
        sources = await repos.get_grouped_news_sources_bulk(
            session,
            [event.id for event in events],
        )
        custom_topic_ids = [topic.id for topic in topics]
        event_ids = [event.id for event in events]
        broad_topics = await repos.get_custom_topic_topic_ids(
            session,
            custom_topic_ids,
        )
        event_topics = await repos.get_grouped_news_topics_bulk(
            session,
            event_ids,
        )
        decisions = await repos.list_grouped_news_custom_topics_for_scope(
            session,
            event_ids,
            custom_topic_ids,
        )

    topics_by_id = {topic.id: topic for topic in topics}
    events_by_id = {event.id: event for event in events}
    sources_by_event: dict[int, list[Any]] = {}
    for source in sources:
        sources_by_event.setdefault(source.grouped_news_id, []).append(source)
    snippets_by_event = {
        event_id: source_texts(event_sources)
        for event_id, event_sources in sources_by_event.items()
    }

    allowed_pairs: set[tuple[int, int]] = set()
    for event in events:
        labels = event_topics.get(event.id, set())
        for topic in topics:
            if topic.scope_mode == "all":
                allowed_pairs.add((event.id, topic.id))
            elif labels & broad_topics.get(topic.id, set()):
                allowed_pairs.add((event.id, topic.id))

    solved_pairs = {
        (decision.grouped_news_id, decision.custom_topic_id)
        for decision in decisions
        if decision.matcher == "llm"
        and decision.matcher_version == ROUTING_MATCHER_VERSION
        and decision.custom_topic_id in topics_by_id
        and decision.topic_version
        == topics_by_id[decision.custom_topic_id].version
    }

    candidates = select_candidates(
        events,
        topics,
        snippets_by_event,
        limit=candidate_limit,
        allowed_pairs=allowed_pairs,
        excluded_pairs=solved_pairs,
    )
    if not candidates:
        await _delete_stale_decisions(session_factory, topics)
        return 0

    candidate_pairs = {
        (candidate.event_id, candidate.topic_id)
        for candidate in candidates
    }
    candidate_event_ids = {candidate.event_id for candidate in candidates}
    candidate_topic_ids = {candidate.topic_id for candidate in candidates}
    candidate_events = [
        events_by_id[event_id]
        for event_id in events_by_id
        if event_id in candidate_event_ids
    ]
    candidate_topics = [
        topics_by_id[topic_id]
        for topic_id in topics_by_id
        if topic_id in candidate_topic_ids
    ]

    matches = await verify_candidates(
        llm_client,
        candidate_topics,
        candidate_events,
        snippets_by_event,
        candidate_pairs,
    )
    passed = filter_by_strictness(matches, topics_by_id)

    now = utcnow()
    rows = [
        {
            "grouped_news_id": match.grouped_news_id,
            "custom_topic_id": match.custom_topic_id,
            "relevance": match.relevance,
            "confidence": match.confidence,
            "reason": match.reason,
            "matcher": "llm",
            "topic_version": topics_by_id[match.custom_topic_id].version,
            "matcher_version": ROUTING_MATCHER_VERSION,
            "decided_at": now,
        }
        for match in passed
    ]

    async with session_factory() as session:
        for topic in topics:
            await repos.delete_stale_grouped_news_custom_topics(
                session,
                topic.id,
                topic.version,
                ROUTING_MATCHER_VERSION,
            )
        await repos.delete_grouped_news_custom_topics_for_pairs(
            session,
            sorted(candidate_pairs),
        )
        await repos.upsert_grouped_news_custom_topics(session, rows)
        await session.commit()

    logger.info(
        "routing channel=%s candidates=%s matches=%s written=%s",
        channel_id,
        len(candidates),
        len(matches),
        len(passed),
    )
    return len(passed)


async def verify_candidates(
    llm_client,
    topics: list[Any],
    events: list[Any],
    snippets_by_event: dict[int, list[str]],
    candidate_pairs: set[tuple[int, int]],
) -> list[RoutingMatch]:
    """Read-only lexical-candidate verification.

    Builds the routing prompt, asks the LLM and validates the response.
    The function never writes routing decisions, so the topic preview can
    reuse it for unsaved topics.
    """

    messages = _build_messages(
        topics,
        events,
        snippets_by_event,
        sorted(candidate_pairs),
    )
    with usage_scope(purpose="routing"):
        raw = await llm_client.chat(
            messages,
            json_mode=True,
            timeout=60,
        )
    return parse_routing_response(raw, candidate_pairs)


async def route_groups(ctx: dict) -> None:
    """Periodic routing task over channels with active custom topics."""

    session_factory = ctx["session_factory"]
    llm_client = ctx["routing_llm"]

    async with session_factory() as session:
        channels = await repos.list_channels_with_active_custom_topics(
            session
        )
    if not channels:
        logger.info("routing: нет каналов с активными темами")
        return

    async with redis_lock(
        ctx.get("redis"),
        routing_lock(),
        ROUTING_LOCK_TTL_SEC,
    ) as acquired:
        if not acquired:
            logger.info("routing уже выполняется")
            return

        for channel_id in channels:
            try:
                await route_channel_topics(
                    session_factory,
                    llm_client,
                    channel_id,
                )
            except Exception:
                logger.exception(
                    "Ошибка роутинга канала channel_id=%s",
                    channel_id,
                )


async def _delete_stale_decisions(session_factory, topics: list[Any]) -> None:
    async with session_factory() as session:
        for topic in topics:
            await repos.delete_stale_grouped_news_custom_topics(
                session,
                topic.id,
                topic.version,
                ROUTING_MATCHER_VERSION,
            )
        await session.commit()


def _build_messages(
    topics: list[Any],
    events: list[Any],
    snippets_by_event: dict[int, list[str]],
    candidate_pairs: list[tuple[int, int]],
) -> list[dict]:
    payload = {
        "topics": [
            {
                "custom_topic_id": topic.id,
                "name": topic.name,
                "description": topic.description,
                "include_keywords": topic.include_keywords,
                "synonyms": topic.synonyms,
                "exclude_keywords": topic.exclude_keywords,
            }
            for topic in topics
        ],
        "events": [
            {
                "grouped_news_id": event.id,
                "title": event.title,
                "snippets": snippets_by_event.get(event.id, [])[
                    :ROUTING_MAX_SNIPPETS
                ],
            }
            for event in events
        ],
        "candidate_pairs": [
            {
                "grouped_news_id": grouped_news_id,
                "custom_topic_id": custom_topic_id,
            }
            for grouped_news_id, custom_topic_id in candidate_pairs
        ],
    }
    for event in payload["events"]:
        event["snippets"] = [
            snippet[:ROUTING_MAX_SNIPPET_CHARS]
            for snippet in event["snippets"]
        ]

    prompt = load_prompt("routing_v1")
    payload_json = json.dumps(payload, ensure_ascii=False)
    user_template = prompt.get("user")
    user_content = (
        user_template.format(payload_json=payload_json)
        if user_template
        else payload_json
    )
    return [
        {
            "role": "system",
            "content": prompt.get("system", "").strip(),
        },
        {"role": "user", "content": user_content},
    ]


def _extract_json(raw: str) -> dict:
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RoutingValidationError(
            f"LLM returned invalid JSON: {exc}"
        ) from exc
    if not isinstance(data, dict):
        raise RoutingValidationError("LLM response must be a JSON object")
    return data


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


__all__ = [
    "ROUTING_MATCHER_VERSION",
    "RoutingMatch",
    "RoutingValidationError",
    "parse_routing_response",
    "strictness_allows",
    "filter_by_strictness",
    "verify_candidates",
    "route_channel_topics",
    "route_groups",
]

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable

from db.repos_core import ROUTING_CANDIDATE_LIMIT
from text.normalize import NormalizedText, normalize


MATCHER_VERSION = "lexical_v1"
TITLE_WEIGHT = 2.0
SNIPPET_WEIGHT = 1.0
_KEYWORD_SPLIT_RE = re.compile(r"[,;\n]+")


@dataclass(frozen=True)
class TopicMatch:
    event_id: int
    topic_id: int
    score: float
    topic_version: int
    matcher_version: str
    matched_terms: tuple[str, ...]


@dataclass(frozen=True)
class _Term:
    lemmas: frozenset[str]
    numbers: frozenset[str]
    dates: frozenset[date]
    label: str


def match_event(
    event: Any,
    topic: Any,
    snippets: Iterable[str | None] = (),
) -> TopicMatch | None:
    """Match one live event against one active custom topic.

    Keywords in the title receive a higher weight than keywords in source
    snippets. Any exclude keyword match is a veto.
    """

    if getattr(topic, "status", "draft") != "active":
        return None

    event_id = int(getattr(event, "id"))
    title = _normalized(getattr(event, "title", "") or "")
    snippet_text = "\n".join(
        value for value in snippets if isinstance(value, str) and value
    )
    snippet = _normalized(snippet_text)

    excludes = _topic_terms(topic, "exclude_keywords")
    for term in excludes:
        if _contains(term, title) or _contains(term, snippet):
            return None

    score = 0.0
    matched: list[str] = []
    for term in _topic_terms(topic, "include_keywords"):
        if _contains(term, title):
            score += TITLE_WEIGHT
            matched.append(term.label)
        elif _contains(term, snippet):
            score += SNIPPET_WEIGHT
            matched.append(term.label)

    for term in _topic_terms(topic, "synonyms"):
        if _contains(term, title):
            score += TITLE_WEIGHT
            matched.append(term.label)
        elif _contains(term, snippet):
            score += SNIPPET_WEIGHT
            matched.append(term.label)

    if score <= 0:
        return None

    return TopicMatch(
        event_id=event_id,
        topic_id=int(getattr(topic, "id")),
        score=score,
        topic_version=int(getattr(topic, "version", 1) or 1),
        matcher_version=MATCHER_VERSION,
        matched_terms=tuple(dict.fromkeys(matched)),
    )


def select_candidates(
    events: Iterable[Any],
    topics: Iterable[Any],
    snippets_by_event: dict[int | str, Iterable[str | None]],
    *,
    limit: int = ROUTING_CANDIDATE_LIMIT,
    allowed_pairs: set[tuple[int, int]] | None = None,
    excluded_pairs: set[tuple[int, int]] | None = None,
) -> list[TopicMatch]:
    """Return top lexical event/topic candidates for one routing tick."""

    active_topics = [
        topic
        for topic in topics
        if getattr(topic, "status", "draft") == "active"
    ]
    candidates: list[TopicMatch] = []
    for event in events:
        event_id = int(getattr(event, "id"))
        snippets = snippets_by_event.get(event_id)
        if snippets is None:
            snippets = snippets_by_event.get(str(event_id), ())
        for topic in active_topics:
            pair = (event_id, int(getattr(topic, "id")))
            if allowed_pairs is not None and pair not in allowed_pairs:
                continue
            if excluded_pairs is not None and pair in excluded_pairs:
                continue
            matched = match_event(event, topic, snippets)
            if matched is not None:
                candidates.append(matched)

    candidates.sort(
        key=lambda candidate: (
            -candidate.score,
            candidate.event_id,
            candidate.topic_id,
        )
    )
    return candidates[: max(0, limit)]


def source_texts(sources: Iterable[Any]) -> list[str]:
    """Snippet with body fallback for events created before snippet snapshots."""

    texts: list[str] = []
    for source in sources:
        value = getattr(source, "snippet", None)
        if not value:
            value = getattr(source, "body", None)
        if isinstance(value, str) and value:
            texts.append(value)
    return texts


def _topic_terms(topic: Any, field: str) -> list[_Term]:
    raw = getattr(topic, field, None)
    terms: list[_Term] = []
    seen: set[tuple[frozenset[str], frozenset[str], frozenset[date]]] = set()
    for label in _flatten_keywords(raw):
        normalized = _normalized(label)
        if not (
            normalized.lemmas
            or normalized.numbers
            or normalized.dates
        ):
            continue
        key = (normalized.lemmas, normalized.numbers, normalized.dates)
        if key in seen:
            continue
        seen.add(key)
        terms.append(
            _Term(
                lemmas=normalized.lemmas,
                numbers=normalized.numbers,
                dates=normalized.dates,
                label=label,
            )
        )
    return terms


def _flatten_keywords(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [
            part.strip()
            for part in _KEYWORD_SPLIT_RE.split(value)
            if part.strip()
        ]
    if isinstance(value, dict):
        result: list[str] = []
        for key, nested in value.items():
            result.extend(_flatten_keywords(key))
            result.extend(_flatten_keywords(nested))
        return result
    if isinstance(value, (list, tuple, set)):
        result: list[str] = []
        for item in value:
            result.extend(_flatten_keywords(item))
        return result
    return []


def _normalized(value: str) -> NormalizedText:
    return normalize(value)


def _contains(term: _Term, text: NormalizedText) -> bool:
    return (
        term.lemmas <= text.lemmas
        and term.numbers <= text.numbers
        and term.dates <= text.dates
    )


__all__ = [
    "MATCHER_VERSION",
    "TopicMatch",
    "match_event",
    "select_candidates",
    "source_texts",
]

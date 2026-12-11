"""Keyword profile helpers for the custom topic wizard."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from gen.generate import load_prompt
from llm.usage import usage_scope


class TopicKeywordError(ValueError):
    """The LLM or the user returned an unusable keyword profile."""


@dataclass(frozen=True)
class TopicKeywordProfile:
    include_keywords: list[str]
    synonyms: list[str]
    exclude_keywords: list[str]


_INCLUDE_ALIASES = {
    "включить",
    "включать",
    "ключи",
    "ключевые",
    "include",
    "include_keywords",
}
_SYNONYM_ALIASES = {
    "синонимы",
    "синоним",
    "synonyms",
    "synonym",
}
_EXCLUDE_ALIASES = {
    "исключить",
    "исключения",
    "стоп",
    "стоп-слова",
    "exclude",
    "exclude_keywords",
}
_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def _clean_list(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise TopicKeywordError("keyword profile fields must be arrays")
    cleaned: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise TopicKeywordError("keyword profile items must be strings")
        text = item.strip()
        if text and text not in cleaned:
            cleaned.append(text)
    return cleaned


def parse_topic_keywords_response(raw: str) -> TopicKeywordProfile:
    text = _FENCE_RE.sub("", raw.strip())
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise TopicKeywordError(f"LLM returned invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise TopicKeywordError("LLM response must be a JSON object")
    missing = [
        field
        for field in (
            "include_keywords",
            "synonyms",
            "exclude_keywords",
        )
        if field not in data
    ]
    if missing:
        raise TopicKeywordError(
            f"LLM response misses fields: {', '.join(missing)}"
        )
    return TopicKeywordProfile(
        include_keywords=_clean_list(data.get("include_keywords")),
        synonyms=_clean_list(data.get("synonyms")),
        exclude_keywords=_clean_list(data.get("exclude_keywords")),
    )


def keyword_messages(name: str, description: str) -> list[dict]:
    prompt = load_prompt("topic_keywords_v1")
    payload = json.dumps(
        {
            "name": name,
            "description": description,
        },
        ensure_ascii=False,
    )
    user_template = prompt.get("user") or "{payload_json}"
    return [
        {
            "role": "system",
            "content": str(prompt.get("system") or "").strip(),
        },
        {
            "role": "user",
            "content": user_template.format(payload_json=payload),
        },
    ]


async def generate_topic_keywords(
    llm_client,
    name: str,
    description: str,
    *,
    channel_id: int | None = None,
) -> TopicKeywordProfile:
    with usage_scope(channel_id=channel_id, purpose="topic_keywords"):
        raw = await llm_client.chat(
            keyword_messages(name, description),
            json_mode=True,
            timeout=60,
        )
    return parse_topic_keywords_response(raw)


def _split_values(value: str) -> list[str]:
    return [
        part.strip()
        for part in re.split(r"[,;\n]+", value)
        if part.strip()
    ]


def parse_manual_keywords(text: str) -> TopicKeywordProfile:
    """Parse a user-edited profile.

    Supported shape:
        включить: ставка, ЦБ
        синонимы: регулятор
        исключить: спорт

    Unlabelled lines are treated as include keywords.
    """

    include: list[str] = []
    synonyms: list[str] = []
    exclude: list[str] = []
    current = include
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        label, separator, value = stripped.partition(":")
        normalized = label.strip().lower().replace("ё", "е")
        if separator and normalized in _INCLUDE_ALIASES:
            current = include
            values = value
        elif separator and normalized in _SYNONYM_ALIASES:
            current = synonyms
            values = value
        elif separator and normalized in _EXCLUDE_ALIASES:
            current = exclude
            values = value
        elif separator and normalized.startswith(("включ", "синоним", "исключ", "стоп")):
            if normalized.startswith("включ"):
                current = include
            elif normalized.startswith("синоним"):
                current = synonyms
            else:
                current = exclude
            values = value
        else:
            values = stripped
        current.extend(
            item for item in _split_values(values) if item not in current
        )

    return TopicKeywordProfile(
        include_keywords=include,
        synonyms=synonyms,
        exclude_keywords=exclude,
    )


def profile_to_data(profile: TopicKeywordProfile) -> dict:
    return {
        "include_keywords": profile.include_keywords,
        "synonyms": profile.synonyms,
        "exclude_keywords": profile.exclude_keywords,
    }


__all__ = [
    "TopicKeywordError",
    "TopicKeywordProfile",
    "generate_topic_keywords",
    "keyword_messages",
    "parse_manual_keywords",
    "parse_topic_keywords_response",
    "profile_to_data",
]

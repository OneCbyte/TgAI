from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from functools import lru_cache

from pymorphy3 import MorphAnalyzer


_MORPH = MorphAnalyzer()

_WORD_RE = re.compile(
    r"[A-Za-zА-Яа-яЁё]+(?:[-'][A-Za-zА-Яа-яЁё]+)*"
)
_NUMBER_RE = re.compile(r"(?<!\d)\d+(?:[.,]\d+)?(?!\d)")

_DATE_PATTERNS = (
    re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"),
    re.compile(r"\b(\d{1,2})[./](\d{1,2})[./](\d{2,4})\b"),
    re.compile(
        r"\b(\d{1,2})\s+"
        r"(января|февраля|марта|апреля|мая|июня|июля|августа|"
        r"сентября|октября|ноября|декабря)"
        r"\s+(\d{4})\b",
        re.IGNORECASE,
    ),
)

_MONTHS = {
    "января": 1,
    "февраля": 2,
    "марта": 3,
    "апреля": 4,
    "мая": 5,
    "июня": 6,
    "июля": 7,
    "августа": 8,
    "сентября": 9,
    "октября": 10,
    "ноября": 11,
    "декабря": 12,
}

_STOPWORDS = frozenset(
    {
        "а",
        "без",
        "более",
        "бы",
        "был",
        "была",
        "были",
        "было",
        "быть",
        "в",
        "вам",
        "вас",
        "весь",
        "во",
        "вот",
        "все",
        "всего",
        "вы",
        "где",
        "да",
        "даже",
        "для",
        "до",
        "его",
        "ее",
        "если",
        "есть",
        "еще",
        "же",
        "за",
        "здесь",
        "и",
        "из",
        "или",
        "им",
        "их",
        "к",
        "как",
        "ко",
        "когда",
        "кто",
        "ли",
        "мне",
        "может",
        "мы",
        "на",
        "над",
        "надо",
        "наш",
        "не",
        "нельзя",
        "нет",
        "ни",
        "но",
        "ну",
        "о",
        "об",
        "однако",
        "он",
        "она",
        "они",
        "оно",
        "от",
        "по",
        "под",
        "при",
        "с",
        "сам",
        "свой",
        "себя",
        "так",
        "также",
        "такой",
        "там",
        "те",
        "тем",
        "то",
        "того",
        "тоже",
        "только",
        "том",
        "ты",
        "у",
        "уже",
        "хотя",
        "чего",
        "чей",
        "чем",
        "что",
        "чтобы",
        "чье",
        "эта",
        "эти",
        "это",
        "этот",
        "я",
        "the",
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "to",
        "was",
        "were",
        "with",
    }
)


@dataclass(frozen=True)
class NormalizedText:
    """Stable text features used by grouping and topic matching."""

    lemmas: frozenset[str]
    entities: frozenset[str]
    numbers: frozenset[str]
    dates: frozenset[date]


@lru_cache(maxsize=8192)
def normalize(text: str) -> NormalizedText:
    """Return lemmas, capitalized entities, numbers and full dates."""

    value = text or ""
    dates, date_spans = _extract_dates(value)

    numbers = set()
    for match in _NUMBER_RE.finditer(value):
        if _overlaps(match.span(), date_spans):
            continue
        numbers.add(_normalize_number(match.group()))

    lemmas: set[str] = set()
    entities: set[str] = set()
    for match in _WORD_RE.finditer(value):
        word = match.group()
        lowered = word.lower()
        if len(lowered) < 2 or lowered in _STOPWORDS:
            continue
        lemma = _MORPH.parse(lowered)[0].normal_form
        if len(lemma) < 2 or lemma in _STOPWORDS:
            continue
        lemmas.add(lemma)
        if word[0].isupper():
            entities.add(lemma)

    return NormalizedText(
        lemmas=frozenset(lemmas),
        entities=frozenset(entities),
        numbers=frozenset(numbers),
        dates=frozenset(dates),
    )


def _extract_dates(text: str) -> tuple[set[date], list[tuple[int, int]]]:
    dates: set[date] = set()
    spans: list[tuple[int, int]] = []

    for pattern in _DATE_PATTERNS:
        for match in pattern.finditer(text):
            parsed = _parse_date_match(match)
            spans.append(match.span())
            if parsed is not None:
                dates.add(parsed)
    return dates, spans


def _parse_date_match(match: re.Match) -> date | None:
    groups = match.groups()
    try:
        if len(groups) == 3 and groups[0].isdigit() and len(groups[0]) == 4:
            year, month, day = int(groups[0]), int(groups[1]), int(groups[2])
        elif len(groups) == 3 and groups[1].isdigit():
            day, month, year = int(groups[0]), int(groups[1]), int(groups[2])
            if year < 100:
                year += 2000 if year < 70 else 1900
        elif len(groups) == 3:
            day, month, year = (
                int(groups[0]),
                _MONTHS[groups[1].lower()],
                int(groups[2]),
            )
        else:
            return None
        return date(year, month, day)
    except (KeyError, ValueError):
        return None


def _overlaps(span: tuple[int, int], spans: list[tuple[int, int]]) -> bool:
    return any(span[0] < end and span[1] > start for start, end in spans)


def _normalize_number(value: str) -> str:
    normalized = value.replace(",", ".")
    if "." not in normalized:
        normalized = normalized.lstrip("0") or "0"
    return normalized


__all__ = ["NormalizedText", "normalize"]

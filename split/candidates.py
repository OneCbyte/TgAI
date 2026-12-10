from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any

from db.repos_core import GROUPING_EXISTING_LIMIT, GROUPING_INDEX_MAX_GROUPS
from text.normalize import NormalizedText, normalize


ENTITY_BONUS = 2.0
NUMBER_BONUS = 3.0
DATE_MATCH_BONUS = 2.0
DATE_MISMATCH_PENALTY = 2.5
DATE_MISMATCH_DAYS = 1


def select_group_candidates(
    items: list[dict],
    groups: list[Any],
    *,
    limit: int = GROUPING_EXISTING_LIMIT,
    max_index_groups: int = GROUPING_INDEX_MAX_GROUPS,
) -> list[Any]:
    """Select fresh groups lexically close to the incoming news batch.

    ``groups`` should already be the freshest live groups; extra groups beyond
    ``max_index_groups`` are ignored to keep the index bounded. If there are
    fewer similar groups than ``limit``, the rest are filled with the freshest
    groups (the pre-Stage-7 behavior).
    """

    if not groups or limit <= 0:
        return []

    ordered_groups = sorted(
        groups,
        key=lambda group: (
            getattr(group, "created_at", None) or datetime.min,
            getattr(group, "id", 0),
        ),
        reverse=True,
    )[:max_index_groups]

    features: dict[int, NormalizedText] = {}
    lemma_index: dict[str, set[int]] = defaultdict(set)
    entity_index: dict[str, set[int]] = defaultdict(set)
    number_index: dict[str, set[int]] = defaultdict(set)
    date_index: dict[Any, set[int]] = defaultdict(set)

    for group in ordered_groups:
        group_id = int(group.id)
        normalized = normalize(group.title or "")
        features[group_id] = normalized
        for lemma in normalized.lemmas:
            lemma_index[lemma].add(group_id)
        for entity in normalized.entities:
            entity_index[entity].add(group_id)
        for number in normalized.numbers:
            number_index[number].add(group_id)
        for value in normalized.dates:
            date_index[value].add(group_id)

    document_count = max(1, len(features))
    document_frequency = Counter(
        lemma
        for normalized in features.values()
        for lemma in normalized.lemmas
    )

    scores: dict[int, float] = defaultdict(float)
    for item in items:
        normalized = normalize(
            f"{item.get('title', '')} {item.get('snippet') or ''}"
        )
        for lemma in normalized.lemmas:
            idf = math.log(
                (document_count + 1) / (document_frequency[lemma] + 1)
            ) + 1.0
            for group_id in lemma_index.get(lemma, ()):
                scores[group_id] += idf
        for entity in normalized.entities:
            for group_id in entity_index.get(entity, ()):
                scores[group_id] += ENTITY_BONUS
        for number in normalized.numbers:
            for group_id in number_index.get(number, ()):
                scores[group_id] += NUMBER_BONUS
        for value in normalized.dates:
            for group_id in date_index.get(value, ()):
                scores[group_id] += DATE_MATCH_BONUS

        for group_id, group_features in features.items():
            if not normalized.dates or not group_features.dates:
                continue
            min_days = min(
                abs((left - right).days)
                for left in normalized.dates
                for right in group_features.dates
            )
            if min_days > DATE_MISMATCH_DAYS:
                scores[group_id] -= DATE_MISMATCH_PENALTY

    ranked = sorted(
        ordered_groups,
        key=lambda group: (
            scores.get(int(group.id), 0.0),
            getattr(group, "created_at", None) or datetime.min,
            getattr(group, "id", 0),
        ),
        reverse=True,
    )
    selected: list[Any] = []
    selected_ids: set[int] = set()
    for group in ranked:
        group_id = int(group.id)
        if scores.get(group_id, 0.0) <= 0:
            continue
        selected.append(group)
        selected_ids.add(group_id)
        if len(selected) >= limit:
            return selected

    for group in ordered_groups:
        group_id = int(group.id)
        if group_id in selected_ids:
            continue
        selected.append(group)
        selected_ids.add(group_id)
        if len(selected) >= limit:
            break
    return selected


__all__ = ["select_group_candidates"]

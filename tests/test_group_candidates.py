from datetime import datetime, timedelta
from types import SimpleNamespace

from split.candidates import select_group_candidates


def _group(group_id: int, title: str, created_at: datetime):
    return SimpleNamespace(
        id=group_id,
        title=title,
        created_at=created_at,
    )


def test_selects_lexically_similar_group_over_newer_unrelated():
    now = datetime(2026, 1, 1, 12, 0, 0)
    groups = [
        _group(
            1,
            "ЦБ повысил ключевую ставку до 17%",
            now - timedelta(hours=2),
        ),
        _group(
            2,
            "Сборная России выиграла товарищеский матч",
            now,
        ),
        _group(
            3,
            "Новый закон о защите данных",
            now - timedelta(minutes=10),
        ),
    ]
    items = [
        {
            "title": "Банк России поднял ключевую ставку до 17%",
            "snippet": "ЦБ повысил ставку",
        }
    ]

    selected = select_group_candidates(items, groups, limit=2)

    assert selected[0].id == 1
    assert len(selected) == 2


def test_falls_back_to_freshest_groups_without_lexical_match():
    now = datetime(2026, 1, 1, 12, 0, 0)
    groups = [
        _group(1, "Космический аппарат вышел на орбиту", now),
        _group(2, "Открыт новый музей", now - timedelta(minutes=5)),
        _group(3, "Изменены правила рыболовства", now - timedelta(minutes=10)),
    ]
    items = [{"title": "Курс валюты изменился", "snippet": None}]

    selected = select_group_candidates(items, groups, limit=2)

    assert [group.id for group in selected] == [1, 2]


def test_candidate_limit_is_enforced():
    now = datetime(2026, 1, 1, 12, 0, 0)
    groups = [
        _group(index, f"Новость про событие {index}", now)
        for index in range(1, 46)
    ]
    items = [{"title": "Событие 44", "snippet": None}]

    selected = select_group_candidates(items, groups, limit=5)

    assert len(selected) == 5
    assert selected[0].id == 44


def test_common_numbers_and_dates_are_enough_to_block():
    now = datetime(2026, 1, 1, 12, 0, 0)
    groups = [
        _group(
            1,
            "Совет директоров 12.12.2025 повысил ставку до 17%",
            now - timedelta(hours=3),
        ),
        _group(2, "Другое событие", now),
    ]
    items = [
        {
            "title": "Банк России 12.12.2025 поднял ставку до 17%",
            "snippet": None,
        }
    ]

    selected = select_group_candidates(items, groups, limit=1)

    assert selected[0].id == 1

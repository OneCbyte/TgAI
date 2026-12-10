from datetime import date

from text.normalize import normalize


def test_normalize_extracts_lemmas_entities_numbers_and_dates():
    normalized = normalize(
        "ЦБ повысил ключевую ставку до 17% 12.12.2025"
    )

    assert {"цб", "повысить", "ставка"} <= normalized.lemmas
    assert "цб" in normalized.entities
    assert "17" in normalized.numbers
    assert date(2025, 12, 12) in normalized.dates


def test_normalize_supports_russian_month_and_iso_dates():
    assert date(2025, 12, 12) in normalize("12 декабря 2025").dates
    assert date(2025, 12, 12) in normalize("2025-12-12").dates


def test_normalize_lemmatizes_word_forms():
    normalized = normalize("ставки повысились")

    assert "ставка" in normalized.lemmas
    assert "повыситься" in normalized.lemmas


def test_normalize_empty_text_is_safe():
    normalized = normalize("")

    assert normalized.lemmas == frozenset()
    assert normalized.entities == frozenset()
    assert normalized.numbers == frozenset()
    assert normalized.dates == frozenset()

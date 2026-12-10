from types import SimpleNamespace

from routing.matcher import (
    MATCHER_VERSION,
    match_event,
    select_candidates,
    source_texts,
)


def _topic(
    topic_id: int,
    *,
    include=None,
    synonyms=None,
    exclude=None,
    status: str = "active",
):
    return SimpleNamespace(
        id=topic_id,
        include_keywords=include,
        synonyms=synonyms,
        exclude_keywords=exclude,
        status=status,
        version=3,
    )


def _event(event_id: int, title: str):
    return SimpleNamespace(id=event_id, title=title)


def test_title_hit_weighs_more_than_snippet_hit():
    topic = _topic(1, include=["ключевая ставка"])

    title_match = match_event(
        _event(1, "ЦБ повысил ключевую ставку"),
        topic,
        ["другой текст"],
    )
    snippet_match = match_event(
        _event(2, "Другое событие"),
        topic,
        ["ЦБ повысил ключевую ставку"],
    )

    assert title_match is not None
    assert snippet_match is not None
    assert title_match.score > snippet_match.score
    assert title_match.matcher_version == MATCHER_VERSION
    assert title_match.topic_version == 3


def test_synonym_and_number_match():
    topic = _topic(
        1,
        include=["ключевая ставка"],
        synonyms={"банк россии": ["центробанк"]},
    )
    event = _event(
        1,
        "Центробанк повысил ключевую ставку до 17%",
    )

    matched = match_event(event, topic)

    assert matched is not None
    assert matched.score >= 4.0
    assert "17" not in matched.matched_terms


def test_exclude_keyword_vetoes_topic():
    topic = _topic(
        1,
        include=["ставка"],
        exclude=["спорт"],
    )
    event = _event(1, "Ставка и спорт")

    assert match_event(event, topic) is None


def test_zero_score_and_paused_topic_do_not_match():
    event = _event(1, "Космический аппарат вышел на орбиту")

    assert match_event(event, _topic(1, include=["ставка"])) is None
    assert (
        match_event(
            event,
            _topic(2, include=["космический"], status="paused"),
        )
        is None
    )


def test_select_candidates_limits_to_twenty_active_matches():
    event = _event(1, "Ставка повышена")
    topics = [
        _topic(topic_id, include=["ставка"])
        for topic_id in range(1, 26)
    ]
    topics.append(_topic(100, include=["ставка"], status="paused"))

    candidates = select_candidates(
        [event],
        topics,
        {1: []},
    )

    assert len(candidates) == 20
    assert all(candidate.topic_id != 100 for candidate in candidates)


def test_source_texts_falls_back_to_body():
    sources = [
        SimpleNamespace(snippet=None, body="Полный текст"),
        SimpleNamespace(snippet="Короткий сниппет", body="Игнорируется"),
    ]

    assert source_texts(sources) == ["Полный текст", "Короткий сниппет"]

import pytest

from text.links import contains_bare_url


@pytest.mark.parametrize(
    "text",
    [
        "Подробности: https://example.com/news",
        "Смотри http://example.com",
        "Канал t.me/example",
        "Сайт www.example.com",
        "Источник: example.com/news",
        "Домен рбк.рф",
    ],
)
def test_contains_bare_url_detects_links(text):
    assert contains_bare_url(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "",
        None,
        "Обычный текст без ссылок.",
        "Цифры 17.5 и 1.2.3",
        "Т.е. это не домен.",
        "США. Россия.",
        "@username без ссылки",
        "user@example.com",
    ],
)
def test_contains_bare_url_ignores_plain_text(text):
    assert contains_bare_url(text) is False

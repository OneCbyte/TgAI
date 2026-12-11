import re


# Telegram auto-links bare URLs, so generated posts with links must go through
# manual review instead of automatic publication.
_URL_RE = re.compile(
    r"(?iu)(?<![\w@])(?:"
    r"(?:https?://|www\.)[^\s]+"
    r"|"
    r"(?:[a-z0-9а-яё](?:[a-z0-9а-яё-]{0,61}[a-z0-9а-яё])?\.)+"
    r"[a-zа-яё]{2,}(?:[/:?#][^\s]*)?"
    r")"
)


def contains_bare_url(text: str | None) -> bool:
    return bool(text and _URL_RE.search(text))


__all__ = ["contains_bare_url"]

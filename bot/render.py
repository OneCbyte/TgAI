import html
import re


def utf16_len(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def to_plain(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\*\*(.*?)\*\*", r"\1", text, flags=re.DOTALL)
    text = re.sub(r"(?m)^[ \t]*#+[ \t]*", "", text)
    return re.sub(r"\n(?:[ \t]*\n){2,}", "\n\n", text)


def trim_plain(text: str, limit: int) -> str:
    if utf16_len(text) <= limit:
        return text
    if limit <= 0:
        return ""

    ellipsis = "…"
    content_limit = limit - utf16_len(ellipsis)
    parts = []
    current_length = 0

    for part in re.findall(r"\S+|\s+", text):
        part_length = utf16_len(part)
        if current_length + part_length > content_limit:
            break
        parts.append(part)
        current_length += part_length

    return "".join(parts).rstrip() + ellipsis


def render_post_html(
    plain: str,
    source_url: str | None = None,
    limit: int = 4096,
) -> str:
    text = to_plain(plain)
    text = trim_plain(text, limit)
    rendered = html.escape(text)
    if source_url:
        escaped_url = html.escape(source_url, quote=True)
        rendered += f'\n\n<a href="{escaped_url}">Источник</a>'
    return rendered


def preview_text(plain: str, version: int) -> str:
    return (
        f"📝 Черновик (версия {version})\n\n"
        + to_plain(plain)
        + "\n\n—Approve/Reject/Редактировать—"
    )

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


def _source_link_items(
    source_links: list[dict] | None,
    source_url: str | None,
) -> list[dict]:
    if source_links:
        return [
            {
                "source_name": str(link.get("source_name") or "Источник"),
                "url": link.get("url"),
            }
            for link in source_links
        ]
    if source_url:
        return [{"source_name": "Источник", "url": source_url}]
    return []


def _source_footer_html(
    source_links: list[dict] | None,
    source_url: str | None,
) -> str:
    links = _source_link_items(source_links, source_url)
    if not links:
        return ""
    linked_index = next(
        (index for index, link in enumerate(links) if link.get("url")),
        None,
    )
    if linked_index is None:
        label = html.escape(links[0]["source_name"])
    else:
        link = links[linked_index]
        label = (
            f'<a href="{html.escape(str(link["url"]), quote=True)}">'
            f"{html.escape(link['source_name'])}</a>"
        )
    suffix = f" и ещё {len(links) - 1}" if len(links) > 1 else ""
    return f"\n\nИсточник: {label}{suffix}"


def _source_footer_plain(
    source_links: list[dict] | None,
) -> str:
    links = _source_link_items(source_links, None)
    if not links:
        return ""
    linked_index = next(
        (index for index, link in enumerate(links) if link.get("url")),
        None,
    )
    if linked_index is None:
        label = links[0]["source_name"]
    else:
        link = links[linked_index]
        label = f"{link['source_name']} — {link['url']}"
    suffix = f" и ещё {len(links) - 1}" if len(links) > 1 else ""
    return f"\n\nИсточник: {label}{suffix}"


def render_post_html(
    plain: str,
    source_url: str | None = None,
    limit: int = 4096,
    source_links: list[dict] | None = None,
) -> str:
    text = to_plain(plain)
    footer = _source_footer_html(source_links, source_url)
    text = trim_plain(text, max(0, limit - utf16_len(footer)))
    rendered = html.escape(text)
    return rendered + footer


def preview_text(
    plain: str,
    version: int,
    source_links: list[dict] | None = None,
) -> str:
    footer = _source_footer_plain(source_links)
    return (
        f"📝 Черновик (версия {version})\n\n"
        + to_plain(plain)
        + footer
        + "\n\n—Approve/Reject/Редактировать—"
    )

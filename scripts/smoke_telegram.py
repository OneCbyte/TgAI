"""Read a few posts from public Telegram channels via the authorized session.

Usage:
    python -m scripts.smoke_telegram
    python -m scripts.smoke_telegram --channels durov,telegram --limit 3

The script never joins channels and never writes to the database. It is not
part of pytest; live access is checked separately from the mocked test suite.
"""

import argparse
import asyncio
import sys
from collections.abc import Callable

from parsers.telegram import (
    TelegramChannelPreview,
    TelegramSessionError,
    build_telegram_preview_parser,
)


async def smoke_channel(
    username: str,
    *,
    limit: int = 3,
    parser_factory: Callable[[str], object] | None = None,
) -> TelegramChannelPreview:
    factory = parser_factory or build_telegram_preview_parser
    parser = factory(username)
    try:
        return await parser.preview_channel(limit=limit)
    finally:
        close = getattr(parser, "close", None)
        if callable(close):
            await close()


async def main(channels: list[str], limit: int) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    for username in channels:
        try:
            preview = await smoke_channel(username, limit=limit)
        except TelegramSessionError as exc:
            print(f"{username}: ОШИБКА: {exc}", file=sys.stderr)
            print(
                "Проверьте TELEGRAM_API_ID/HASH и session-файл, затем "
                "перезапустите авторизацию.",
                file=sys.stderr,
            )
            return 1
        except Exception as exc:
            print(f"{username}: ОШИБКА: {exc}", file=sys.stderr)
            return 1

        print(
            f"{preview.title or username} "
            f"(@{preview.username or username}) id={preview.tg_channel_id}"
        )
        for item in preview.items[:limit]:
            date = (
                item.published_at.isoformat()
                if item.published_at is not None
                else "—"
            )
            print(f"  {item.title} | {date} | @{preview.username or username}")
    return 0


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--channels",
        default="durov,telegram",
        help="Comma-separated public channel usernames",
    )
    parser.add_argument("--limit", type=int, default=3)
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    channels = [
        value.strip().lstrip("@")
        for value in args.channels.split(",")
        if value.strip()
    ]
    raise SystemExit(asyncio.run(main(channels, args.limit)))

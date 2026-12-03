"""Send a system notification to every reachable bot user.

The script uses the bot token without starting polling, so it can run while
``bot.main`` is stopped (for maintenance, updates and recovery messages).

Usage:
    python -m scripts.notify --text "Бот снова работает" --kind recovery
    python -m scripts.notify --text "Проверка" --dry-run
"""

import argparse
import asyncio
import logging
from dataclasses import dataclass

from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)

from config import settings
from db import repos
from db.session import make_engine, make_session_factory
from runtime_guard import verify_runtime_identity


logger = logging.getLogger(__name__)

KIND_CHOICES = ("maintenance", "update", "recovery", "incident", "info")
SEND_DELAY_SEC = 0.05
MAX_RETRIES = 3


@dataclass
class DeliveryStats:
    total: int = 0
    sent: int = 0
    failed: int = 0
    blocked: int = 0
    skipped: int = 0


def _is_blocked_error(exc: Exception) -> bool:
    if isinstance(exc, TelegramForbiddenError):
        return True
    text = str(exc).lower()
    return "chat not found" in text or "bot was blocked" in text


async def _send_with_retry(
    bot: Bot,
    chat_id: int,
    text: str,
    *,
    sleep=asyncio.sleep,
) -> str:
    for attempt in range(MAX_RETRIES + 1):
        try:
            await bot.send_message(chat_id, text)
            return "sent"
        except TelegramRetryAfter as exc:
            if attempt >= MAX_RETRIES:
                logger.warning(
                    "FloodWait исчерпал повторы chat=%s: %s",
                    chat_id,
                    exc,
                )
                return "failed"
            await sleep(float(exc.retry_after) + 0.5)
        except (TelegramBadRequest, TelegramForbiddenError) as exc:
            logger.warning(
                "Не удалось отправить системное уведомление chat=%s: %s",
                chat_id,
                exc,
            )
            return "blocked" if _is_blocked_error(exc) else "failed"
        except Exception:
            logger.exception(
                "Ошибка отправки системного уведомления chat=%s",
                chat_id,
            )
            return "failed"
    return "failed"


async def deliver(
    bot: Bot,
    session_factory,
    text: str,
    kind: str,
    *,
    dry_run: bool = False,
    delay: float = SEND_DELAY_SEC,
    sleep=asyncio.sleep,
) -> DeliveryStats:
    async with session_factory() as session:
        recipients, skipped = await repos.list_notification_recipients(session)
        await session.commit()

    stats = DeliveryStats(total=len(recipients), skipped=skipped)
    if dry_run:
        return stats

    attempts: list[tuple[int, int, str]] = []
    blocked_chat_ids: list[int] = []
    for client in recipients:
        chat_id = int(client.tg_chat_id)
        outcome = await _send_with_retry(
            bot,
            chat_id,
            text,
            sleep=sleep,
        )
        attempts.append((client.id, chat_id, outcome))
        if outcome == "sent":
            stats.sent += 1
        elif outcome == "blocked":
            stats.blocked += 1
            blocked_chat_ids.append(chat_id)
        else:
            stats.failed += 1
        if delay:
            await sleep(delay)

    async with session_factory() as session:
        for chat_id in blocked_chat_ids:
            await repos.mark_client_blocked(session, chat_id)
        for client_id, _chat_id, outcome in attempts:
            repos.add_notification_log(
                session,
                client_id=client_id,
                kind="system_notice",
                payload={
                    "type": kind,
                    "text": text,
                    "source": "cli",
                    "status": outcome,
                },
            )
        await session.commit()

    return stats


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Отправить системное уведомление всем пользователям бота.",
    )
    parser.add_argument(
        "--text",
        required=True,
        help="Текст уведомления.",
    )
    parser.add_argument(
        "--kind",
        choices=KIND_CHOICES,
        default="info",
        help="Тип уведомления для журнала.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Только посчитать получателей, ничего не отправлять.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Подтвердить реальную отправку всем пользователям.",
    )
    return parser.parse_args(argv)


async def _run(args: argparse.Namespace) -> DeliveryStats:
    engine = make_engine()
    session_factory = make_session_factory(engine)
    session = (
        AiohttpSession(proxy=settings.proxy_url)
        if settings.proxy_url
        else None
    )
    bot = Bot(token=settings.bot_token, session=session)
    try:
        await verify_runtime_identity(bot)
        return await deliver(
            bot,
            session_factory,
            args.text,
            args.kind,
            dry_run=args.dry_run,
        )
    finally:
        await bot.session.close()
        await engine.dispose()


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    args = _parse_args(argv)
    if not args.dry_run and not args.yes:
        print(
            "Отправка всем пользователям требует явного --yes. "
            "Для проверки используйте --dry-run."
        )
        raise SystemExit(2)
    if len(args.text) > 4096:
        print("Текст длиннее 4096 символов; отправка невозможна.")
        raise SystemExit(2)
    stats = asyncio.run(_run(args))
    print(
        f"sent={stats.sent}, failed={stats.failed}, "
        f"blocked={stats.blocked}, skipped={stats.skipped}, "
        f"total={stats.total}"
    )


if __name__ == "__main__":
    main()


__all__ = [
    "DeliveryStats",
    "deliver",
    "main",
]

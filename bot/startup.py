import logging

from aiogram import Bot
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from config import settings
from db import repos
from notifications import notify_chat, notify_operator


logger = logging.getLogger(__name__)
STARTUP_TEXT = "✅ NewsShifter запущен и готов к работе."


async def notify_startup(
    bot: Bot,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await notify_operator(bot, STARTUP_TEXT)

    try:
        async with session_factory() as session:
            owner_chat_ids = await repos.list_owner_chat_ids(session)
    except Exception:
        logger.exception(
            "Не удалось получить владельцев каналов для уведомления о запуске"
        )
        return

    for chat_id in owner_chat_ids:
        if chat_id == settings.operator_chat_id:
            continue
        await notify_chat(
            bot,
            chat_id,
            STARTUP_TEXT,
            session_factory=session_factory,
        )


__all__ = ["STARTUP_TEXT", "notify_startup"]

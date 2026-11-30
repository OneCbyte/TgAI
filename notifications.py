import logging

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

from config import settings


logger = logging.getLogger(__name__)


async def notify_chat(bot, chat_id: int, text: str) -> bool:
    try:
        await bot.send_message(chat_id, text)
        return True
    except (TelegramBadRequest, TelegramForbiddenError) as exc:
        logger.warning(
            "Не удалось отправить уведомление chat=%s: %s",
            chat_id,
            exc,
        )
        return False
    except Exception:
        logger.exception("Не удалось отправить уведомление chat=%s", chat_id)
        return False


async def notify_operator(bot, text: str) -> bool:
    if settings.operator_chat_id is None:
        logger.warning("OPERATOR_CHAT_ID не задан; уведомление оператору не отправлено")
        return False
    return await notify_chat(bot, settings.operator_chat_id, text)


__all__ = ["notify_chat", "notify_operator"]

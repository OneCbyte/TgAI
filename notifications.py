import logging

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

from config import settings
from db import repos


logger = logging.getLogger(__name__)


async def notify_chat(
    bot,
    chat_id: int,
    text: str,
    *,
    session_factory=None,
    **kwargs,
) -> bool:
    try:
        await bot.send_message(chat_id, text, **kwargs)
        return True
    except (TelegramBadRequest, TelegramForbiddenError) as exc:
        logger.warning(
            "Не удалось отправить уведомление chat=%s: %s",
            chat_id,
            exc,
        )
        if session_factory is not None and (
            isinstance(exc, TelegramForbiddenError)
            or "chat not found" in str(exc).lower()
        ):
            try:
                async with session_factory() as session:
                    await repos.mark_client_blocked(session, chat_id)
                    await session.commit()
            except Exception:
                logger.exception(
                    "Не удалось пометить клиента заблокированным chat=%s",
                    chat_id,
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

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.types import BotCommand
from aiogram.fsm.storage.redis import RedisStorage

from bot import (
    handlers_chat_member,
    handlers_connect,
    handlers_content,
    handlers_drafts,
    handlers_main_menu,
    handlers_menu,
    handlers_new_post,
    handlers_prompts,
    handlers_settings,
)
from bot.deps import engine, session_factory
from bot.startup import notify_startup
from config import settings


logger = logging.getLogger(__name__)
BOT_DESCRIPTION = (
    "TgAI помогает управлять несколькими Telegram-каналами: собирает новости, "
    "создаёт черновики и публикует их после согласования или автоматически. "
    "В каждом канале есть владелец и администраторы; администраторов приглашают "
    "по ссылке. Выбирай текущий канал командой /list. Начни с /start."
)
BOT_SHORT_DESCRIPTION = (
    "Несколько каналов, черновики с согласованием и автопубликация."
)
BOT_COMMANDS = [
    BotCommand(command="start", description="Главное меню"),
    BotCommand(command="connect", description="Подключить канал"),
    BotCommand(command="list", description="Каналы и выбор текущего"),
    BotCommand(command="settings", description="Настройки текущего канала"),
    BotCommand(command="sleep", description="Режим сна: пауза автогенерации"),
    BotCommand(command="length", description="Длина поста"),
    BotCommand(command="style", description="Оформление поста"),
    BotCommand(command="persona", description="Стиль речи"),
    BotCommand(command="emotions", description="Эмоциональный тон"),
    BotCommand(command="status", description="Статус текущего канала"),
    BotCommand(command="new_post", description="Создать черновик поста"),
    BotCommand(command="notifications", description="Ваши уведомления"),
    BotCommand(command="invite", description="Ссылка для администратора"),
    BotCommand(command="members", description="Участники текущего канала"),
    BotCommand(command="unlink", description="Отключить канал или выйти"),
]


session = AiohttpSession(proxy=settings.proxy_url) if settings.proxy_url else None
bot = Bot(token=settings.bot_token, session=session)
storage = RedisStorage.from_url(settings.redis_url)
dp = Dispatcher(storage=storage)

dp.include_router(handlers_connect.router)
dp.include_router(handlers_main_menu.router)
dp.include_router(handlers_settings.router)
dp.include_router(handlers_content.router)
dp.include_router(handlers_prompts.router)
dp.include_router(handlers_drafts.router)
dp.include_router(handlers_new_post.router)
dp.include_router(handlers_chat_member.router)
dp.include_router(handlers_menu.router)


async def main() -> None:
    try:
        try:
            await bot.set_my_description(description=BOT_DESCRIPTION)
            await bot.set_my_short_description(
                short_description=BOT_SHORT_DESCRIPTION
            )
            await bot.set_my_commands(BOT_COMMANDS)
        except Exception:
            logger.exception("Не удалось обновить описание или команды бота")

        await bot.delete_webhook(drop_pending_updates=True)

        try:
            await notify_startup(bot, session_factory)
        except Exception:
            logger.exception("Не удалось отправить сообщение о запуске")

        await dp.start_polling(bot)
    finally:
        try:
            await bot.session.close()
        finally:
            await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.fsm.storage.redis import RedisStorage

from bot import handlers_connect, handlers_settings
from config import settings


session = AiohttpSession(proxy=settings.proxy_url) if settings.proxy_url else None
bot = Bot(token=settings.bot_token, session=session)
storage = RedisStorage.from_url(settings.redis_url)
dp = Dispatcher(storage=storage)

dp.include_router(handlers_connect.router)
dp.include_router(handlers_settings.router)


async def main() -> None:
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())

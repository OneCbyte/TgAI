import asyncio

from aiogram import Bot, Dispatcher, types
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.filters import Command

from config import settings
from db import repos
from db.session import make_engine, make_session_factory


session = AiohttpSession(proxy=settings.proxy_url) if settings.proxy_url else None
bot = Bot(token=settings.bot_token, session=session)
dp = Dispatcher()

engine = make_engine()
session_factory = make_session_factory(engine)


@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    async with session_factory() as session:
        await repos.upsert_client(
            session,
            tg_user_id=message.from_user.id,
            tg_chat_id=message.chat.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        await session.commit()

    await message.answer(
        "Привет! Ты зарегистрирован в TgAI. Это скелет Дня 1 — полный функционал позже."
    )


async def main():
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

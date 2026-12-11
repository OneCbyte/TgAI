import asyncio
import contextlib
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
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
    handlers_queue,
    handlers_settings,
    handlers_sources,
    handlers_topics,
)
from bot.commands import BOT_COMMANDS
from bot.deps import engine, session_factory
from bot.polling_lock import PollingLockHandle, polling_lock
from bot.startup import notify_startup
from config import settings
from llm.usage import (
    build_db_usage_recorder,
    set_usage_recorder,
)
from notifications import notify_operator
from runtime_guard import verify_runtime_identity


logger = logging.getLogger(__name__)
POLLING_STOP_TIMEOUT_SEC = 10
BOT_DESCRIPTION = (
    "NewsShifter — бот для авторов и редакций Telegram-каналов: собирает новости, "
    "готовит черновики и публикует посты после согласования или автоматически. "
    "В каждом канале есть владелец и администраторы. Текущий канал и все "
    "разделы — в главном меню /start."
)
BOT_SHORT_DESCRIPTION = (
    "Сбор новостей, черновики с согласованием и автопубликация."
)


session = AiohttpSession(proxy=settings.proxy_url) if settings.proxy_url else None
bot = Bot(token=settings.bot_token, session=session)
storage = RedisStorage.from_url(settings.redis_url)
dp = Dispatcher(storage=storage)

dp.include_router(handlers_connect.router)
dp.include_router(handlers_main_menu.router)
dp.include_router(handlers_topics.router)
dp.include_router(handlers_sources.router)
dp.include_router(handlers_settings.router)
dp.include_router(handlers_content.router)
dp.include_router(handlers_prompts.router)
dp.include_router(handlers_drafts.router)
dp.include_router(handlers_new_post.router)
dp.include_router(handlers_queue.router)
dp.include_router(handlers_chat_member.router)
dp.include_router(handlers_menu.router)


async def _notify_lock_loss(bot: Bot, reason: str) -> None:
    try:
        await asyncio.wait_for(
            notify_operator(
                bot,
                f"CRITICAL: polling остановлен — {reason}",
            ),
            timeout=POLLING_STOP_TIMEOUT_SEC,
        )
    except Exception:
        logger.exception(
            "Не удалось уведомить оператора о потере polling lock"
        )


async def _poll_until_lock_lost(
    dp: Dispatcher,
    bot: Bot,
    handle: PollingLockHandle,
) -> None:
    polling_task = asyncio.create_task(dp.start_polling(bot))
    lost_task = asyncio.create_task(handle.lost.wait())
    try:
        done, _ = await asyncio.wait(
            {polling_task, lost_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        if lost_task in done:
            reason = handle.reason or "polling lock потерян"
            logger.critical("Останавливаю polling: %s", reason)
            await _notify_lock_loss(bot, reason)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(
                    dp.stop_polling(),
                    timeout=POLLING_STOP_TIMEOUT_SEC,
                )
            try:
                await asyncio.wait_for(
                    polling_task,
                    timeout=POLLING_STOP_TIMEOUT_SEC,
                )
            except (asyncio.CancelledError, asyncio.TimeoutError):
                polling_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await polling_task
            except Exception:
                logger.exception(
                    "Polling завершился с ошибкой после потери lock"
                )
            raise SystemExit(1)
        await polling_task
    finally:
        lost_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await lost_task


async def main() -> None:
    set_usage_recorder(build_db_usage_recorder(session_factory))
    try:
        try:
            await verify_runtime_identity(bot)
        except Exception:
            logger.critical(
                "Проверка runtime identity не пройдена; бот не запущен",
                exc_info=True,
            )
            raise

        try:
            await bot.set_my_description(description=BOT_DESCRIPTION)
            await bot.set_my_short_description(
                short_description=BOT_SHORT_DESCRIPTION
            )
            await bot.set_my_commands(BOT_COMMANDS)
        except Exception:
            logger.exception("Не удалось обновить описание или команды бота")

        async with polling_lock() as lock:
            await bot.delete_webhook(drop_pending_updates=True)

            try:
                await notify_startup(bot, session_factory)
            except Exception:
                logger.exception("Не удалось отправить сообщение о запуске")

            await _poll_until_lock_lost(dp, bot, lock)
    finally:
        try:
            await bot.session.close()
        finally:
            await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())

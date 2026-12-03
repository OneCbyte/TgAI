import logging

from aiogram import Router, types
from aiogram.filters import Command

from bot.deps import get_arq, session_factory
from db import repos
from redis_keys import channel_lock
from redis_lock import redis_lock


logger = logging.getLogger(__name__)
router = Router()
LOCK_TTL_SEC = 60


async def clear_queue_for_channel(
    channel_id: int,
    channel_label: str,
) -> tuple[bool, int, str]:
    try:
        arq = await get_arq()
    except Exception:
        logger.exception("clear_queue redis connection failed channel=%s", channel_id)
        return (
            False,
            0,
            "Не удалось получить блокировку канала. Попробуйте позже.",
        )

    cleared = 0
    try:
        async with redis_lock(
            arq,
            channel_lock(channel_id),
            LOCK_TTL_SEC,
        ) as acquired:
            if not acquired:
                return (
                    False,
                    0,
                    "Генерация уже выполняется. Повторите очистку позже.",
                )
            async with session_factory() as session:
                cleared = await repos.clear_generation_queue(session, channel_id)
                await session.commit()
    except Exception:
        logger.exception("clear_queue failed channel=%s", channel_id)
        return (
            False,
            0,
            "Не удалось очистить очередь. Попробуйте позже.",
        )

    if cleared:
        text = (
            f"🧹 Канал «{channel_label}»: очередь очищена, "
            f"пропущено групп — {cleared}."
        )
    else:
        text = f"Канал «{channel_label}»: очередь уже пуста."
    return True, cleared, text


@router.message(Command("clear_queue"))
async def cmd_clear_queue(message: types.Message) -> None:
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=message.from_user.id,
            tg_chat_id=message.chat.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        channel = await repos.resolve_active_channel(session, client_id)
        if channel is None:
            await session.commit()
            await message.answer("Сначала подключите канал: /connect")
            return
        try:
            await repos.require_role(
                session,
                client_id,
                channel.id,
                roles=("owner", "admin"),
            )
        except repos.AccessDenied:
            await session.commit()
            await message.answer(
                "Очищать очередь может только владелец или администратор канала."
            )
            return
        channel_id = channel.id
        channel_label = channel.title or channel.username or str(channel.id)
        await session.commit()

    _, _, text = await clear_queue_for_channel(channel_id, channel_label)
    await message.answer(text)


__all__ = ["router"]

import logging
from datetime import timedelta

from aiogram import Bot

from bot.deps import session_factory
from db import repos
from db.session import utcnow


logger = logging.getLogger(__name__)
IDENTITY_REFRESH_TTL = timedelta(minutes=10)


async def sync_active_channel_identity(
    bot: Bot,
    user,
    chat_id: int,
) -> None:
    """Refresh the stored title and username of the active channel."""
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=user.id,
            tg_chat_id=chat_id,
            username=getattr(user, "username", None),
            first_name=getattr(user, "first_name", None),
        )
        channel = await repos.resolve_active_channel(session, client_id)
        await session.commit()
        if channel is None:
            return
        if (
            channel.rights_checked_at is not None
            and utcnow() - channel.rights_checked_at < IDENTITY_REFRESH_TTL
        ):
            return
        channel_id = channel.id
        tg_channel_id = channel.tg_channel_id
        stored_title = channel.title

    try:
        chat = await bot.get_chat(tg_channel_id)
    except Exception:
        logger.info(
            "Не удалось обновить данные канала %s",
            channel_id,
            exc_info=True,
        )
        return

    title = getattr(chat, "title", None) or stored_title
    username_value = getattr(chat, "username", None)
    username = f"@{username_value}" if username_value else None

    async with session_factory() as session:
        await repos.update_channel_identity(
            session,
            channel_id,
            title=title,
            username=username,
        )
        await session.commit()


__all__ = ["sync_active_channel_identity"]

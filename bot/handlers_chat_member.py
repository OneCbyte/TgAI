import logging

from aiogram import Bot, F, Router, types
from aiogram.enums import ChatMemberStatus

from bot.deps import session_factory
from bot.keyboards import recheck_keyboard
from bot.ui import safe_edit_text
from db import models as m
from db import repos
from db.session import utcnow


logger = logging.getLogger(__name__)
router = Router()


NOTIFICATION_KINDS = {
    ChatMemberStatus.RESTRICTED: "rights_lost",
    ChatMemberStatus.LEFT: "bot_removed",
    ChatMemberStatus.KICKED: "bot_removed",
}


@router.my_chat_member()
async def handle_my_chat_member(event: types.ChatMemberUpdated, bot: Bot) -> None:
    if event.chat.type != "channel":
        return

    new_status = event.new_chat_member.status
    if new_status not in NOTIFICATION_KINDS:
        return

    if new_status == ChatMemberStatus.RESTRICTED and bool(
        getattr(event.new_chat_member, "can_post_messages", False)
    ):
        return

    owner_chat_id = None
    channel_title = None
    async with session_factory() as session:
        channel = await repos.get_channel_by_tg_id(session, event.chat.id)
        if channel is None:
            await session.commit()
            return

        if new_status in (ChatMemberStatus.LEFT, ChatMemberStatus.KICKED):
            channel.status = "removed"
            label = "Бот удалён из канала"
        else:
            channel.status = "paused_no_rights"
            label = "Право публикации отозвано"

        await repos.set_job_status(session, channel.id, status="paused")
        owner = await repos.get_channel_owner(session, channel.id)
        if owner is not None:
            session.add(
                m.NotificationLog(
                    client_id=owner.id,
                    channel_id=channel.id,
                    kind=NOTIFICATION_KINDS[new_status],
                    payload={"status": channel.status},
                    created_at=utcnow(),
                )
            )
            owner_chat_id = owner.tg_chat_id
        channel_title = channel.title or channel.username or str(channel.id)
        channel_id = channel.id
        await session.commit()

    if owner_chat_id is None:
        return

    try:
        await bot.send_message(
            owner_chat_id,
            f"⚠️ {label}: «{channel_title}». Постинг на паузе.",
            reply_markup=recheck_keyboard(channel_id),
        )
    except Exception:
        logger.exception("Не удалось уведомить владельца канала %s", channel_id)


@router.callback_query(F.data.startswith("recheck:"))
async def recheck_channel(callback: types.CallbackQuery, bot: Bot) -> None:
    try:
        channel_id = int(callback.data.split(":")[1])
    except (ValueError, IndexError):
        await callback.answer("Некорректная кнопка", show_alert=True)
        return

    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=callback.from_user.id,
            tg_chat_id=callback.message.chat.id,
            username=callback.from_user.username,
            first_name=callback.from_user.first_name,
        )
        channel = await session.get(m.Channel, channel_id)
        if channel is None:
            await callback.answer("Канал не найден", show_alert=True)
            return
        try:
            await repos.require_role(
                session,
                client_id,
                channel.id,
                roles=("owner",),
            )
        except repos.AccessDenied:
            await callback.answer("Нет доступа к каналу", show_alert=True)
            return
        tg_channel_id = channel.tg_channel_id
        channel_title = channel.title or channel.username or str(channel.id)
        await session.commit()

    try:
        member = await bot.get_chat_member(tg_channel_id, bot.id)
    except Exception:
        logger.exception("Не удалось проверить права в канале %s", channel_id)
        await callback.answer("Не удалось проверить права", show_alert=True)
        return

    can_post = member.status == ChatMemberStatus.ADMINISTRATOR and bool(
        getattr(member, "can_post_messages", False)
    )
    if not can_post:
        await callback.answer("Прав по-прежнему нет", show_alert=True)
        return

    async with session_factory() as session:
        channel = await session.get(m.Channel, channel_id)
        if channel is None:
            await callback.answer("Канал не найден", show_alert=True)
            return
        channel.status = "active"
        await repos.set_job_status(
            session,
            channel.id,
            status="scheduled",
            next_run_at=utcnow(),
        )
        owner = await repos.get_channel_owner(session, channel.id)
        if owner is not None:
            session.add(
                m.NotificationLog(
                    client_id=owner.id,
                    channel_id=channel.id,
                    kind="reactivated",
                    payload={},
                    created_at=utcnow(),
                )
            )
        await session.commit()

    await safe_edit_text(callback.message, 
        f"Доступ к каналу «{channel_title}» восстановлен ✅"
    )
    await callback.answer("Доступ восстановлен")


__all__ = ["router"]

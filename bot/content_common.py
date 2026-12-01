from db import repos


async def active_owner_channel(session, user, chat_id):
    client_id = await repos.upsert_client(
        session,
        tg_user_id=user.id,
        tg_chat_id=chat_id,
        username=user.username,
        first_name=user.first_name,
    )
    channel = await repos.resolve_active_channel(session, client_id)
    if channel is None:
        return None, "Сначала подключи канал: /connect"
    try:
        await repos.require_role(session, client_id, channel.id, roles=("owner",))
    except repos.AccessDenied:
        label = channel.title or channel.username or str(channel.id)
        return None, f"Канал «{label}»: изменять может только владелец."
    return channel, None


def channel_label(channel) -> str:
    return channel.title or channel.username or str(channel.id)


__all__ = ["active_owner_channel", "channel_label"]

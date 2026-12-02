from datetime import datetime, time, timedelta
import hashlib
import secrets
from typing import Any

from sqlalchemy import delete, exists, func, literal_column, or_, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from contracts.news import NewsItem, NewsSource
from db import models as m
from db.session import utcnow


NEWS_TTL_HOURS = 72
NEWS_SEEN_TTL_HOURS = 72
GROUPED_NEWS_TTL_HOURS = 2
GROUPED_NEWS_BUFFER_TTL_HOURS = 6
DRAFT_TTL_HOURS = 3
PUBLISHED_DRAFT_TTL_HOURS = 1
NOTIFICATION_LOG_TTL_DAYS = 5
IMAGE_CACHE_TTL_DAYS = 7
DRAFTS_CLEANUP_BATCH = 500
TTL_CLEANUP_BATCH = 200


class AccessDenied(Exception):
    pass


class InviteInvalid(Exception):
    pass


class ChannelAlreadyBound(Exception):
    pass


class DraftLimitExceeded(Exception):
    pass


class TopicSelectionError(ValueError):
    pass


async def upsert_client(
    session: AsyncSession,
    tg_user_id: int,
    tg_chat_id: int,
    username: str | None = None,
    first_name: str | None = None,
) -> int:
    statement = mysql_insert(m.Client).values(
        tg_user_id=tg_user_id,
        tg_chat_id=tg_chat_id,
        username=username,
        first_name=first_name,
    )
    statement = statement.on_duplicate_key_update(
        tg_chat_id=statement.inserted.tg_chat_id,
        username=statement.inserted.username,
        first_name=statement.inserted.first_name,
        is_bot_blocked=0,
        updated_at=utcnow(),
    )
    await session.execute(statement)

    client_id = await session.scalar(
        select(m.Client.id).where(m.Client.tg_user_id == tg_user_id)
    )
    if client_id is None:
        raise RuntimeError("Client upsert completed without returning a client id")
    return client_id


async def get_client_timezone(
    session: AsyncSession,
    client_id: int,
) -> str:
    timezone_name = await session.scalar(
        select(m.Client.timezone).where(m.Client.id == client_id)
    )
    return timezone_name or "Europe/Moscow"


async def update_channel_identity(
    session: AsyncSession,
    channel_id: int,
    *,
    title: str | None,
    username: str | None,
) -> None:
    await session.execute(
        update(m.Channel)
        .where(m.Channel.id == channel_id)
        .values(
            title=title,
            username=username,
            rights_checked_at=utcnow(),
            updated_at=utcnow(),
        )
    )


async def mark_client_blocked(session: AsyncSession, tg_chat_id: int) -> None:
    await session.execute(
        update(m.Client)
        .where(m.Client.tg_chat_id == tg_chat_id)
        .values(is_bot_blocked=1)
    )


async def get_channel_by_tg_id(
    session: AsyncSession,
    tg_channel_id: int,
) -> m.Channel | None:
    return await session.scalar(
        select(m.Channel).where(m.Channel.tg_channel_id == tg_channel_id)
    )


async def get_channel_by_id(
    session: AsyncSession,
    channel_id: int,
) -> m.Channel | None:
    return await session.get(m.Channel, channel_id)


async def get_channel_owner(
    session: AsyncSession,
    channel_id: int,
) -> m.Client | None:
    result = await session.execute(
        select(m.Client)
        .join(m.ChannelMember, m.ChannelMember.client_id == m.Client.id)
        .where(
            m.ChannelMember.channel_id == channel_id,
            m.ChannelMember.role == "owner",
        )
        .order_by(m.ChannelMember.id)
        .limit(1)
    )
    return result.scalar_one_or_none()


async def get_channel_owner_chat_id(
    session: AsyncSession,
    channel_id: int,
) -> int | None:
    return await session.scalar(
        select(m.Client.tg_chat_id)
        .join(m.ChannelMember, m.ChannelMember.client_id == m.Client.id)
        .where(
            m.ChannelMember.channel_id == channel_id,
            m.ChannelMember.role == "owner",
        )
        .order_by(m.ChannelMember.id)
        .limit(1)
    )


def _owner_member_rank_subquery():
    return (
        select(
            m.ChannelMember.channel_id.label("channel_id"),
            func.min(m.ChannelMember.id).label("member_id"),
        )
        .where(m.ChannelMember.role == "owner")
        .group_by(m.ChannelMember.channel_id)
        .subquery("owner_member_rank")
    )



async def get_channel_by_client_id(
    session: AsyncSession,
    client_id: int,
) -> m.Channel | None:
    return await session.scalar(
        select(m.Channel)
        .join(m.ChannelMember, m.ChannelMember.channel_id == m.Channel.id)
        .where(m.ChannelMember.client_id == client_id)
        .order_by(m.Channel.id)
        .limit(1)
    )


async def get_channels_by_client_id(
    session: AsyncSession,
    client_id: int,
) -> list[m.Channel]:
    result = await session.scalars(
        select(m.Channel)
        .join(m.ChannelMember, m.ChannelMember.channel_id == m.Channel.id)
        .where(m.ChannelMember.client_id == client_id)
        .order_by(m.Channel.id)
    )
    return list(result.all())


async def get_channel_settings(
    session: AsyncSession,
    channel_id: int,
) -> m.ChannelSetting | None:
    return await session.scalar(
        select(m.ChannelSetting).where(m.ChannelSetting.channel_id == channel_id)
    )


async def get_membership(
    session: AsyncSession,
    client_id: int,
    channel_id: int,
) -> m.ChannelMember | None:
    return await session.scalar(
        select(m.ChannelMember).where(
            m.ChannelMember.client_id == client_id,
            m.ChannelMember.channel_id == channel_id,
        )
    )


async def get_channel_member(
    session: AsyncSession,
    channel_id: int,
    client_id: int,
) -> m.ChannelMember | None:
    """Backward-compatible alias for get_membership."""
    return await get_membership(session, client_id, channel_id)


async def require_role(
    session: AsyncSession,
    client_id: int,
    channel_id: int,
    roles: tuple[str, ...] = ("owner", "admin"),
) -> m.ChannelMember:
    membership = await get_membership(session, client_id, channel_id)
    if membership is None or membership.role not in roles:
        raise AccessDenied(f"Client {client_id} has no allowed role in channel {channel_id}")
    return membership


async def list_client_channels(
    session: AsyncSession,
    client_id: int,
) -> list[dict]:
    result = await session.execute(
        select(m.Channel, m.ChannelMember.role)
        .join(m.ChannelMember, m.ChannelMember.channel_id == m.Channel.id)
        .where(m.ChannelMember.client_id == client_id)
        .order_by(m.Channel.id)
    )
    return [
        {"channel": channel, "role": role}
        for channel, role in result.all()
    ]


async def add_member(
    session: AsyncSession,
    channel_id: int,
    client_id: int,
    role: str = "admin",
    invited_by: int | None = None,
) -> None:
    values = {
        "channel_id": channel_id,
        "client_id": client_id,
        "role": role,
        "invited_by": invited_by,
    }
    channel_settings = await get_channel_settings(session, channel_id)
    if channel_settings is not None:
        values["notify_publications"] = int(channel_settings.notify_publications)

    existing_role = await session.scalar(
        select(m.ChannelMember.role).where(
            m.ChannelMember.channel_id == channel_id,
            m.ChannelMember.client_id == client_id,
        )
    )
    if existing_role == "owner":
        return

    statement = mysql_insert(m.ChannelMember).values(**values)
    await session.execute(
        statement.on_duplicate_key_update(role=statement.inserted.role)
    )


async def remove_member(
    session: AsyncSession,
    channel_id: int,
    client_id: int,
) -> None:
    await session.execute(
        delete(m.ChannelMember).where(
            m.ChannelMember.channel_id == channel_id,
            m.ChannelMember.client_id == client_id,
        )
    )


async def detach_channel(session: AsyncSession, channel_id: int) -> None:
    """Soft-delete a channel and release it from all members.

    The channel row is kept so publications/drafts history and settings survive;
    reconnecting the same Telegram channel reactivates the row in bind_channel.
    """
    now = utcnow()
    await session.execute(
        update(m.Channel)
        .where(m.Channel.id == channel_id)
        .values(status="removed")
    )
    await session.execute(
        update(m.Job)
        .where(m.Job.channel_id == channel_id)
        .values(status="paused")
    )
    await session.execute(
        update(m.ChannelSetting)
        .where(m.ChannelSetting.channel_id == channel_id)
        .values(sleep_enabled=0)
    )
    await session.execute(
        update(m.Draft)
        .where(
            m.Draft.channel_id == channel_id,
            m.Draft.status.in_(("pending", "approved")),
        )
        .values(status="expired")
    )
    await session.execute(
        update(m.ChannelInvite)
        .where(
            m.ChannelInvite.channel_id == channel_id,
            m.ChannelInvite.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    await session.execute(
        update(m.ClientPreference)
        .where(m.ClientPreference.active_channel_id == channel_id)
        .values(active_channel_id=None)
    )
    await session.execute(
        delete(m.ChannelMember).where(m.ChannelMember.channel_id == channel_id)
    )


async def set_member_flags(
    session: AsyncSession,
    channel_id: int,
    client_id: int,
    notify_approvals: int | None = None,
    notify_publications: int | None = None,
) -> None:
    values = {
        key: value
        for key, value in {
            "notify_approvals": notify_approvals,
            "notify_publications": notify_publications,
        }.items()
        if value is not None
    }
    if not values:
        return

    await session.execute(
        update(m.ChannelMember)
        .where(
            m.ChannelMember.channel_id == channel_id,
            m.ChannelMember.client_id == client_id,
        )
        .values(**values)
    )


async def create_invite(
    session: AsyncSession,
    channel_id: int,
    created_by: int,
    ttl_hours: int = 24,
    max_uses: int = 1,
) -> str:
    token = secrets.token_urlsafe(16)
    session.add(
        m.ChannelInvite(
            channel_id=channel_id,
            token=token,
            created_by=created_by,
            expires_at=utcnow() + timedelta(hours=ttl_hours),
            max_uses=max_uses,
            used_count=0,
        )
    )
    await session.flush()
    return token


async def consume_invite(
    session: AsyncSession,
    token: str,
    client_id: int,
) -> int:
    now = utcnow()
    result = await session.execute(
        update(m.ChannelInvite)
        .where(
            m.ChannelInvite.token == token,
            m.ChannelInvite.revoked_at.is_(None),
            m.ChannelInvite.expires_at > now,
            m.ChannelInvite.used_count < m.ChannelInvite.max_uses,
        )
        .values(used_count=m.ChannelInvite.used_count + 1)
    )
    if result.rowcount != 1:
        raise InviteInvalid("Invite is invalid, expired, revoked, or already used")

    invite = (
        await session.execute(
            select(m.ChannelInvite.channel_id, m.ChannelInvite.created_by).where(
                m.ChannelInvite.token == token
            )
        )
    ).first()
    if invite is None:
        raise InviteInvalid("Invite no longer exists")

    channel_id, created_by = invite
    await add_member(
        session,
        channel_id,
        client_id,
        role="admin",
        invited_by=created_by,
    )
    return channel_id


async def list_members(
    session: AsyncSession,
    channel_id: int,
) -> list[dict]:
    result = await session.execute(
        select(
            m.Client,
            m.ChannelMember.role,
            m.ChannelMember.notify_approvals,
            m.ChannelMember.notify_publications,
        )
        .join(m.ChannelMember, m.ChannelMember.client_id == m.Client.id)
        .where(m.ChannelMember.channel_id == channel_id)
        .order_by(m.Client.id)
    )
    return [
        {
            "client": client,
            "role": role,
            "notify_approvals": notify_approvals,
            "notify_publications": notify_publications,
            "username": client.username,
        }
        for client, role, notify_approvals, notify_publications in result.all()
    ]


async def list_publication_notification_chats(
    session: AsyncSession,
    channel_id: int,
    author_client_id: int | None = None,
    include_author: bool = False,
) -> list[int]:
    chat_ids: list[int] = []
    if include_author and author_client_id is not None:
        author_chat_id = await session.scalar(
            select(m.Client.tg_chat_id).where(
                m.Client.id == author_client_id,
                m.Client.is_bot_blocked == 0,
            )
        )
        if author_chat_id is not None:
            chat_ids.append(author_chat_id)

    member_chat_ids = await session.scalars(
        select(m.Client.tg_chat_id)
        .join(m.ChannelMember, m.ChannelMember.client_id == m.Client.id)
        .where(
            m.ChannelMember.channel_id == channel_id,
            m.ChannelMember.notify_publications == 1,
            m.Client.tg_chat_id.is_not(None),
            m.Client.is_bot_blocked == 0,
        )
        .order_by(m.Client.id)
    )
    chat_ids.extend(member_chat_ids.all())
    return list(dict.fromkeys(chat_ids))


async def list_owner_chat_ids(session: AsyncSession) -> list[int]:
    result = await session.scalars(
        select(m.Client.tg_chat_id)
        .join(m.ChannelMember, m.ChannelMember.client_id == m.Client.id)
        .where(
            m.ChannelMember.role == "owner",
            m.Client.tg_chat_id.is_not(None),
            m.Client.is_bot_blocked == 0,
        )
        .distinct()
        .order_by(m.Client.tg_chat_id)
    )
    return list(result.all())


async def list_notification_recipients(
    session: AsyncSession,
) -> tuple[list[m.Client], int]:
    """Return every reachable client once, with the duplicate count.

    System notifications go to all users, regardless of channel roles.
    """
    result = await session.scalars(
        select(m.Client)
        .where(
            m.Client.tg_chat_id.is_not(None),
            m.Client.is_bot_blocked == 0,
        )
        .order_by(m.Client.id)
    )
    recipients: list[m.Client] = []
    seen_chat_ids: set[int] = set()
    skipped = 0
    for client in result.all():
        if client.tg_chat_id in seen_chat_ids:
            skipped += 1
            continue
        seen_chat_ids.add(client.tg_chat_id)
        recipients.append(client)
    return recipients, skipped


async def count_pending_invite_uses(
    session: AsyncSession,
    channel_id: int,
) -> int:
    count = await session.scalar(
        select(
            func.coalesce(
                func.sum(m.ChannelInvite.max_uses - m.ChannelInvite.used_count),
                0,
            )
        ).where(
            m.ChannelInvite.channel_id == channel_id,
            m.ChannelInvite.revoked_at.is_(None),
            m.ChannelInvite.expires_at > utcnow(),
            m.ChannelInvite.used_count < m.ChannelInvite.max_uses,
        )
    )
    return int(count or 0)


async def revoke_invites(
    session: AsyncSession,
    channel_id: int,
) -> None:
    await session.execute(
        update(m.ChannelInvite)
        .where(
            m.ChannelInvite.channel_id == channel_id,
            m.ChannelInvite.revoked_at.is_(None),
        )
        .values(revoked_at=utcnow())
    )


async def _write_active_channel(
    session: AsyncSession,
    client_id: int,
    channel_id: int | None,
) -> None:
    statement = mysql_insert(m.ClientPreference).values(
        client_id=client_id,
        active_channel_id=channel_id,
    )
    await session.execute(
        statement.on_duplicate_key_update(
            active_channel_id=statement.inserted.active_channel_id
        )
    )


async def set_active_channel(
    session: AsyncSession,
    client_id: int,
    channel_id: int,
) -> None:
    await require_role(session, client_id, channel_id)
    await _write_active_channel(session, client_id, channel_id)


async def resolve_active_channel(
    session: AsyncSession,
    client_id: int,
) -> m.Channel | None:
    preference = await session.get(m.ClientPreference, client_id)
    if preference is not None and preference.active_channel_id is not None:
        membership = await get_membership(
            session,
            client_id,
            preference.active_channel_id,
        )
        if membership is not None:
            channel = await session.get(m.Channel, preference.active_channel_id)
            if channel is not None:
                return channel

    channels = await list_client_channels(session, client_id)
    if not channels:
        await _write_active_channel(session, client_id, None)
        return None

    channel = channels[0]["channel"]
    await set_active_channel(session, client_id, channel.id)
    return channel


async def get_active_channel(
    session: AsyncSession,
    client_id: int,
) -> m.Channel | None:
    return await resolve_active_channel(session, client_id)


async def bind_channel(
    session: AsyncSession,
    client_id: int,
    tg_channel_id: int,
    username: str | None = None,
    title: str | None = None,
) -> int:
    channel = await session.scalar(
        select(m.Channel)
        .where(m.Channel.tg_channel_id == tg_channel_id)
        .with_for_update()
    )

    if channel is not None:
        if channel.status in {"active", "paused_no_rights"}:
            membership = await get_membership(session, client_id, channel.id)
            if membership is None or membership.role != "owner":
                raise ChannelAlreadyBound(
                    f"Telegram channel {tg_channel_id} belongs to another client"
                )
            if channel.status == "paused_no_rights":
                await session.execute(
                    update(m.Channel)
                    .where(m.Channel.id == channel.id)
                    .values(status="active")
                )
            await add_member(session, channel.id, client_id, role="owner")
            return channel.id

        if channel.status in {"removed", "deleted"}:
            existing_members = await session.scalar(
                select(func.count(m.ChannelMember.id)).where(
                    m.ChannelMember.channel_id == channel.id
                )
            )
            if existing_members:
                membership = await get_membership(
                    session,
                    client_id,
                    channel.id,
                )
                if membership is None or membership.role != "owner":
                    raise ChannelAlreadyBound(
                        f"Telegram channel {tg_channel_id} belongs to another client"
                    )
            else:
                # The previous owner unlinked the channel. A verified
                # Telegram administrator may claim it, but old custom
                # prompts must not leak to the new owner.
                await reset_channel_prompt_blocks(session, channel.id)
            await session.execute(
                update(m.Channel)
                .where(m.Channel.id == channel.id)
                .values(status="active")
            )
            await add_member(session, channel.id, client_id, role="owner")
        return channel.id

    statement = mysql_insert(m.Channel).values(
        created_by_client_id=client_id,
        tg_channel_id=tg_channel_id,
        username=username,
        title=title,
        status="active",
    )
    result = await session.execute(statement)
    channel_id = result.lastrowid
    if channel_id is None:
        channel_id = await session.scalar(
            select(m.Channel.id).where(m.Channel.tg_channel_id == tg_channel_id)
        )
    if channel_id is None:
        raise RuntimeError("Channel insert completed without returning a channel id")

    channel_id = int(channel_id)
    await add_member(session, channel_id, client_id, role="owner")
    return channel_id


async def save_settings(
    session: AsyncSession,
    channel_id: int,
    mode: str | None = None,
    collect_interval_sec: int | None = None,
    generate_interval_sec: int | None = None,
    generate_batch_size: int | None = None,
    quiet_enabled: int | None = None,
    quiet_from: time | None = None,
    quiet_to: time | None = None,
    show_source_links: int | None = None,
    sleep_enabled: int | None = None,
    drafts_limit: int | None = None,
    post_length: str | None = None,
    post_length_custom: int | None = None,
    clear_post_length_custom: bool = False,
) -> None:
    if collect_interval_sec is not None and not (
        120 <= collect_interval_sec <= 86400
    ):
        raise ValueError(
            "collect_interval_sec must be between 120 and 86400 seconds"
        )
    if generate_interval_sec is not None and not (
        120 <= generate_interval_sec <= 86400
    ):
        raise ValueError(
            "generate_interval_sec must be between 120 and 86400 seconds"
        )

    settings_values = {
        "mode": mode,
        "collect_interval_sec": collect_interval_sec,
        "generate_interval_sec": generate_interval_sec,
        "generate_batch_size": generate_batch_size,
        "quiet_enabled": quiet_enabled,
        "quiet_from": quiet_from,
        "quiet_to": quiet_to,
        "show_source_links": show_source_links,
        "sleep_enabled": sleep_enabled,
        "drafts_limit": drafts_limit,
        "post_length": post_length,
        "post_length_custom": post_length_custom,
    }
    provided_values = {
        key: value for key, value in settings_values.items() if value is not None
    }
    if clear_post_length_custom:
        provided_values["post_length_custom"] = None

    statement = mysql_insert(m.ChannelSetting).values(
        channel_id=channel_id,
        **provided_values,
    )
    if provided_values:
        updates = {key: statement.inserted[key] for key in provided_values}
        updates["updated_at"] = utcnow()
        statement = statement.on_duplicate_key_update(**updates)
    else:
        statement = statement.prefix_with("IGNORE")

    await session.execute(statement)


PROMPT_BLOCK_COLUMNS = {
    "style": "style_block_id",
    "persona": "persona_block_id",
    "emotion": "emotion_block_id",
}


async def list_prompt_blocks(
    session: AsyncSession,
    kind: str,
    channel_id: int,
) -> list[m.PromptBlock]:
    result = await session.scalars(
        select(m.PromptBlock)
        .where(
            m.PromptBlock.kind == kind,
            m.PromptBlock.is_active == 1,
            or_(
                m.PromptBlock.is_system == 1,
                m.PromptBlock.channel_id == channel_id,
            ),
        )
        .order_by(
            m.PromptBlock.is_system.desc(),
            m.PromptBlock.sort_order,
            m.PromptBlock.id,
        )
    )
    return list(result.all())


async def get_prompt_block(
    session: AsyncSession,
    block_id: int,
) -> m.PromptBlock | None:
    return await session.get(m.PromptBlock, block_id)


async def get_prompt_block_by_code(
    session: AsyncSession,
    kind: str,
    code: str,
) -> m.PromptBlock | None:
    return await session.scalar(
        select(m.PromptBlock).where(
            m.PromptBlock.kind == kind,
            m.PromptBlock.code == code,
            m.PromptBlock.is_system == 1,
        )
    )


async def create_custom_prompt_block(
    session: AsyncSession,
    *,
    channel_id: int,
    kind: str,
    title: str,
    body: str,
    created_by_client_id: int | None = None,
) -> int:
    sort_order = await session.scalar(
        select(func.max(m.PromptBlock.sort_order)).where(
            m.PromptBlock.kind == kind,
            m.PromptBlock.channel_id == channel_id,
        )
    )
    block = m.PromptBlock(
        kind=kind,
        code=f"custom_{kind}_{secrets.token_hex(8)}",
        title=title[:128],
        body=body,
        is_system=0,
        channel_id=channel_id,
        created_by_client_id=created_by_client_id,
        sort_order=int(sort_order or 100) + 1,
        version=1,
        is_active=1,
    )
    session.add(block)
    await session.flush()
    return block.id


async def deactivate_prompt_block(
    session: AsyncSession,
    block_id: int,
) -> None:
    block = await get_prompt_block(session, block_id)
    if block is None or block.is_system:
        return
    block.is_active = 0
    block.version += 1


async def get_channel_prompt_selection(
    session: AsyncSession,
    channel_id: int,
) -> dict:
    settings_row = await get_channel_settings(session, channel_id)
    if settings_row is None:
        return {
            "settings": None,
            "style": await get_prompt_block_by_code(session, "style", "news"),
            "persona": None,
            "emotion": None,
        }

    async def active_block(block_id: int | None):
        if block_id is None:
            return None
        block = await get_prompt_block(session, block_id)
        if block is None or not block.is_active:
            return None
        return block

    style = await active_block(settings_row.style_block_id)
    if style is None:
        style = await get_prompt_block_by_code(session, "style", "news")
    persona = await active_block(settings_row.persona_block_id)
    emotion = await active_block(settings_row.emotion_block_id)
    return {
        "settings": settings_row,
        "style": style,
        "persona": persona,
        "emotion": emotion,
    }


async def set_channel_prompt_block(
    session: AsyncSession,
    channel_id: int,
    kind: str,
    block_id: int | None,
) -> None:
    column = PROMPT_BLOCK_COLUMNS.get(kind)
    if column is None:
        raise ValueError(f"Unknown prompt block kind: {kind}")

    if block_id is not None:
        block = await get_prompt_block(session, block_id)
        if (
            block is None
            or not block.is_active
            or block.kind != kind
            or (not block.is_system and block.channel_id != channel_id)
        ):
            raise ValueError(
                f"Prompt block {block_id} is not available for channel {channel_id}"
            )

    await session.execute(
        update(m.ChannelSetting)
        .where(m.ChannelSetting.channel_id == channel_id)
        .values(**{column: block_id})
    )


async def reset_channel_prompt_blocks(
    session: AsyncSession,
    channel_id: int,
) -> None:
    """Deactivate channel-owned prompts and restore safe system defaults."""
    await session.execute(
        update(m.PromptBlock)
        .where(
            m.PromptBlock.channel_id == channel_id,
            m.PromptBlock.is_system == 0,
        )
        .values(
            is_active=0,
            version=m.PromptBlock.version + 1,
        )
    )
    default_style = await get_prompt_block_by_code(session, "style", "news")
    await session.execute(
        update(m.ChannelSetting)
        .where(m.ChannelSetting.channel_id == channel_id)
        .values(
            style_block_id=default_style.id if default_style is not None else None,
            persona_block_id=None,
            emotion_block_id=None,
        )
    )


async def set_channel_topics(
    session: AsyncSession,
    channel_id: int,
    topic_codes: list[str],
) -> None:
    unique_topic_codes: list[str] = []
    for code in dict.fromkeys(topic_codes):
        resolved = resolve_topic_code(code)
        if resolved not in unique_topic_codes:
            unique_topic_codes.append(resolved)

    if "all" in unique_topic_codes and len(unique_topic_codes) > 1:
        raise TopicSelectionError(
            "«Все рубрики» нельзя сочетать с конкретными темами."
        )

    topic_ids_by_code: dict[str, int] = {}

    if unique_topic_codes:
        result = await session.execute(
            select(m.Topic.code, m.Topic.id).where(
                m.Topic.code.in_(unique_topic_codes)
            )
        )
        topic_ids_by_code = {
            topic_code: topic_id for topic_code, topic_id in result.all()
        }
        missing_codes = set(unique_topic_codes) - topic_ids_by_code.keys()
        if missing_codes:
            raise ValueError(f"Unknown topic codes: {sorted(missing_codes)}")

    await session.execute(
        delete(m.ChannelTopic).where(m.ChannelTopic.channel_id == channel_id)
    )
    session.add_all(
        m.ChannelTopic(channel_id=channel_id, topic_id=topic_ids_by_code[topic_code])
        for topic_code in unique_topic_codes
    )


async def get_channel_topic_codes(
    session: AsyncSession,
    channel_id: int,
) -> list[str]:
    result = await session.scalars(
        select(m.Topic.code)
        .join(m.ChannelTopic, m.ChannelTopic.topic_id == m.Topic.id)
        .where(m.ChannelTopic.channel_id == channel_id)
        .order_by(m.Topic.sort_order, m.Topic.code)
    )
    return list(result.all())


async def get_channel_topics(
    session: AsyncSession,
    channel_id: int,
) -> list[m.Topic]:
    result = await session.scalars(
        select(m.Topic)
        .join(m.ChannelTopic, m.ChannelTopic.topic_id == m.Topic.id)
        .where(m.ChannelTopic.channel_id == channel_id)
        .order_by(m.Topic.sort_order, m.Topic.code)
    )
    return list(result.all())


async def get_topic_by_code(
    session: AsyncSession,
    topic_code: str,
) -> m.Topic | None:
    return await session.scalar(
        select(m.Topic).where(m.Topic.code == topic_code)
    )


async def get_channel_primary_topic(
    session: AsyncSession,
    channel_id: int,
) -> m.Topic | None:
    topic = await session.scalar(
        select(m.Topic)
        .join(m.ChannelTopic, m.ChannelTopic.topic_id == m.Topic.id)
        .where(m.ChannelTopic.channel_id == channel_id)
        .order_by(m.Topic.sort_order, m.Topic.code)
        .limit(1)
    )
    if topic is not None:
        return topic
    return await session.scalar(
        select(m.Topic)
        .order_by(m.Topic.sort_order, m.Topic.code)
        .limit(1)
    )


TOPIC_ALIASES: dict[str, str] = {
    "economy": "economics",
    "tech": "science",
    "security": "forces",
}


async def get_active_topics(session: AsyncSession) -> list[m.Topic]:
    result = await session.scalars(
        select(m.Topic)
        .where(
            m.Topic.is_active == 1,
            m.Topic.code.notin_(list(TOPIC_ALIASES)),
        )
        .order_by(m.Topic.sort_order)
    )
    return list(result.all())


def resolve_topic_code(topic_code: str) -> str:
    return TOPIC_ALIASES.get(topic_code, topic_code)


async def create_topic(
    session: AsyncSession,
    code: str,
    name_ru: str,
    section: str = "news",
    sort_order: int = 0,
    is_active: int = 1,
) -> int:
    statement = mysql_insert(m.Topic).values(
        code=code,
        name_ru=name_ru,
        section=section,
        sort_order=sort_order,
        is_active=is_active,
    )
    await session.execute(statement.prefix_with("IGNORE"))
    topic_id = await session.scalar(select(m.Topic.id).where(m.Topic.code == code))
    if topic_id is None:
        raise RuntimeError(f"Topic {code} was not created")
    return topic_id


async def upsert_source_topic(
    session: AsyncSession,
    source_code: str,
    topic_code: str,
    rubric_code: str,
    is_active: int = 1,
) -> None:
    source_id = await session.scalar(
        select(m.Source.id).where(m.Source.code == source_code)
    )
    if source_id is None:
        raise ValueError(f"Unknown source code: {source_code}")
    topic_id = await session.scalar(
        select(m.Topic.id).where(m.Topic.code == topic_code)
    )
    if topic_id is None:
        raise ValueError(f"Unknown topic code: {topic_code}")

    statement = mysql_insert(m.SourceTopicRubric).values(
        source_id=source_id,
        topic_id=topic_id,
        rubric_code=rubric_code,
        is_active=is_active,
    )
    statement = statement.on_duplicate_key_update(
        topic_id=statement.inserted.topic_id,
        is_active=statement.inserted.is_active,
        updated_at=utcnow(),
    )
    await session.execute(statement)


async def remove_source_topic(
    session: AsyncSession,
    source_code: str,
    rubric_code: str,
) -> None:
    source_id = await session.scalar(
        select(m.Source.id).where(m.Source.code == source_code)
    )
    if source_id is None:
        return
    await session.execute(
        delete(m.SourceTopicRubric).where(
            m.SourceTopicRubric.source_id == source_id,
            m.SourceTopicRubric.rubric_code == rubric_code,
        )
    )


async def deactivate_source_topics_except(
    session: AsyncSession,
    source_code: str,
    rubric_codes: set[str],
) -> int:
    source_id = await session.scalar(
        select(m.Source.id).where(m.Source.code == source_code)
    )
    if source_id is None:
        return 0

    statement = update(m.SourceTopicRubric).where(
        m.SourceTopicRubric.source_id == source_id,
        m.SourceTopicRubric.is_active == 1,
    )
    if rubric_codes:
        statement = statement.where(
            m.SourceTopicRubric.rubric_code.notin_(rubric_codes)
        )
    result = await session.execute(statement.values(is_active=0))
    return max(result.rowcount or 0, 0)


async def list_topic_sources(
    session: AsyncSession,
    topic_code: str,
) -> list[dict]:
    result = await session.execute(
        select(
            m.Source.code,
            m.SourceTopicRubric.rubric_code,
            m.SourceTopicRubric.is_active,
        )
        .join(m.Source, m.Source.id == m.SourceTopicRubric.source_id)
        .join(m.Topic, m.Topic.id == m.SourceTopicRubric.topic_id)
        .where(m.Topic.code == topic_code)
        .order_by(m.Source.code, m.SourceTopicRubric.rubric_code)
    )
    return [
        {
            "source_code": source_code,
            "rubric_code": rubric_code,
            "is_active": is_active,
        }
        for source_code, rubric_code, is_active in result.all()
    ]


async def list_source_topics(
    session: AsyncSession,
    source_code: str,
) -> list[dict]:
    result = await session.execute(
        select(
            m.Topic.code,
            m.SourceTopicRubric.rubric_code,
            m.SourceTopicRubric.is_active,
        )
        .join(m.Topic, m.Topic.id == m.SourceTopicRubric.topic_id)
        .join(m.Source, m.Source.id == m.SourceTopicRubric.source_id)
        .where(m.Source.code == source_code)
        .order_by(m.Topic.code, m.SourceTopicRubric.rubric_code)
    )
    return [
        {
            "topic_code": topic_code,
            "rubric_code": rubric_code,
            "is_active": is_active,
        }
        for topic_code, rubric_code, is_active in result.all()
    ]


async def get_topic_rubrics(
    session: AsyncSession,
    topic_code: str,
    source_code: str | None = None,
) -> list[str]:
    statement = (
        select(m.SourceTopicRubric.rubric_code)
        .join(m.Source, m.Source.id == m.SourceTopicRubric.source_id)
        .join(m.Topic, m.Topic.id == m.SourceTopicRubric.topic_id)
        .where(
            m.Topic.code == topic_code,
            m.SourceTopicRubric.is_active == 1,
        )
        .order_by(m.SourceTopicRubric.rubric_code)
    )
    if source_code is not None:
        statement = statement.where(m.Source.code == source_code)
    result = await session.scalars(statement)
    return list(result.all())


def _update_news_item_values(item: NewsItem) -> dict:
    values = {
        "url": func.coalesce(item.url, m.NewsItem.url),
        "body": func.coalesce(item.body, m.NewsItem.body),
        "snippet": func.coalesce(item.snippet, m.NewsItem.snippet),
        "image_url": func.coalesce(item.image_url, m.NewsItem.image_url),
        "published_at": func.coalesce(
            item.published_at,
            m.NewsItem.published_at,
        ),
    }
    image_urls = item.image_urls or ([item.image_url] if item.image_url else None)
    if image_urls:
        values["image_urls"] = image_urls
    return values


async def _touch_news_seen(
    session: AsyncSession,
    *,
    source_id: int,
    topic_id: int,
    item: NewsItem,
    fetched_at: datetime,
) -> bool:
    """Return True if this is the first sighting of the item in the topic."""

    statement = (
        mysql_insert(m.NewsSeen)
        .values(
            source_id=source_id,
            topic_id=topic_id,
            external_id=item.external_id,
            dedup_hash=item.dedup_hash(),
            first_seen_at=fetched_at,
            last_seen_at=fetched_at,
            expires_at=fetched_at + timedelta(hours=NEWS_SEEN_TTL_HOURS),
        )
        .prefix_with("IGNORE")
    )
    result = await session.execute(statement)
    if result.rowcount == 1:
        return True

    await session.execute(
        update(m.NewsSeen)
        .where(
            m.NewsSeen.source_id == source_id,
            m.NewsSeen.topic_id == topic_id,
            m.NewsSeen.external_id == item.external_id,
        )
        .values(
            last_seen_at=fetched_at,
            expires_at=fetched_at + timedelta(hours=NEWS_SEEN_TTL_HOURS),
        )
    )
    return False


async def upsert_news_item(session: AsyncSession, item: NewsItem) -> bool:
    source_code = item.source_code.value
    source_id = await session.scalar(
        select(m.Source.id).where(m.Source.code == source_code)
    )
    if source_id is None:
        raise ValueError(f"Unknown source code: {source_code}")

    topic_id = await session.scalar(
        select(m.Topic.id).where(m.Topic.code == item.topic_code)
    )
    if topic_id is None:
        raise ValueError(f"Unknown topic code: {item.topic_code}")

    fetched_at = item.fetched_at or utcnow()
    existing_id = await session.scalar(
        select(m.NewsItem.id).where(
            m.NewsItem.source_id == source_id,
            m.NewsItem.topic_id == topic_id,
            m.NewsItem.external_id == item.external_id,
        )
    )
    if existing_id is not None:
        await session.execute(
            update(m.NewsItem)
            .where(m.NewsItem.id == existing_id)
            .values(**_update_news_item_values(item))
        )
        await _touch_news_seen(
            session,
            source_id=source_id,
            topic_id=topic_id,
            item=item,
            fetched_at=fetched_at,
        )
        return False

    first_sighting = await _touch_news_seen(
        session,
        source_id=source_id,
        topic_id=topic_id,
        item=item,
        fetched_at=fetched_at,
    )
    if not first_sighting:
        return False

    statement = mysql_insert(m.NewsItem).values(
        source_id=source_id,
        topic_id=topic_id,
        external_id=item.external_id,
        dedup_hash=item.dedup_hash(),
        url=item.url,
        title=item.title,
        snippet=item.snippet,
        body=item.body,
        image_url=item.image_url,
        image_urls=item.image_urls or ([item.image_url] if item.image_url else None),
        tg_file_id=None,
        published_at=item.published_at,
        fetched_at=fetched_at,
        expires_at=fetched_at + timedelta(hours=NEWS_TTL_HOURS),
        status="new",
        grouped_news_id=None,
    )
    result = await session.execute(statement.prefix_with("IGNORE"))
    if result.rowcount == 1:
        return True

    # A concurrent collector inserted the row between our SELECT and INSERT.
    await session.execute(
        update(m.NewsItem)
        .where(
            m.NewsItem.source_id == source_id,
            m.NewsItem.topic_id == topic_id,
            m.NewsItem.external_id == item.external_id,
        )
        .values(**_update_news_item_values(item))
    )
    return False


async def get_new_items(
    session: AsyncSession,
    topic_code: str,
    limit: int | None = None,
) -> list[m.NewsItem]:
    statement = (
        select(m.NewsItem)
        .join(m.Topic, m.Topic.id == m.NewsItem.topic_id)
        .where(m.Topic.code == topic_code, m.NewsItem.status == "new")
        .order_by(m.NewsItem.published_at.desc(), m.NewsItem.fetched_at.desc())
    )
    if limit is not None:
        statement = statement.limit(limit)
    result = await session.scalars(statement)
    return list(result.all())


async def get_recent_grouped_news(
    session: AsyncSession,
    topic_code: str,
    hours: int = GROUPED_NEWS_TTL_HOURS,
    limit: int = 20,
) -> list[m.GroupedNews]:
    now = utcnow()
    cutoff = now - timedelta(hours=hours)
    result = await session.scalars(
        select(m.GroupedNews)
        .join(m.Topic, m.Topic.id == m.GroupedNews.topic_id)
        .where(
            m.Topic.code == topic_code,
            m.GroupedNews.status == "fresh",
            m.GroupedNews.created_at >= cutoff,
            m.GroupedNews.expires_at > now,
        )
        .order_by(m.GroupedNews.created_at.desc())
        .limit(limit)
    )
    return list(result.all())


async def get_grouped_news_by_fingerprint(
    session: AsyncSession,
    fingerprint: str,
) -> m.GroupedNews | None:
    return await session.scalar(
        select(m.GroupedNews).where(m.GroupedNews.fingerprint == fingerprint)
    )


async def get_grouped_news_sources(
    session: AsyncSession,
    grouped_news_id: int,
) -> list[m.GroupedNewsSource]:
    result = await session.scalars(
        select(m.GroupedNewsSource)
        .where(m.GroupedNewsSource.grouped_news_id == grouped_news_id)
        .order_by(m.GroupedNewsSource.position, m.GroupedNewsSource.id)
    )
    sources = list(result.all())
    missing = [
        source
        for source in sources
        if not source.body and source.news_item_id is not None
    ]
    if missing:
        item_ids = [source.news_item_id for source in missing]
        rows = await session.execute(
            select(
                m.NewsItem.id,
                m.NewsItem.body,
                m.NewsItem.snippet,
            ).where(m.NewsItem.id.in_(item_ids))
        )
        by_id = {
            row.id: row.body or row.snippet
            for row in rows
        }
        for source in missing:
            source.body = by_id.get(source.news_item_id)
    return sources


async def count_grouped_news_sources(
    session: AsyncSession,
    grouped_news_id: int,
) -> int:
    count = await session.scalar(
        select(func.count(m.GroupedNewsSource.id)).where(
            m.GroupedNewsSource.grouped_news_id == grouped_news_id
        )
    )
    return int(count or 0)


async def list_source_names(session: AsyncSession) -> dict[int, str]:
    result = await session.execute(
        select(m.Source.id, m.Source.display_name, m.Source.code)
    )
    return {
        source_id: display_name or code
        for source_id, display_name, code in result.all()
    }


async def get_grouped_news_image_urls(
    session: AsyncSession,
    grouped_news_id: int,
) -> list[str]:
    sources = list(
        (
            await session.execute(
                select(
                    m.GroupedNewsSource.image_urls,
                    m.GroupedNewsSource.news_item_id,
                )
                .where(m.GroupedNewsSource.grouped_news_id == grouped_news_id)
                .order_by(
                    m.GroupedNewsSource.position,
                    m.GroupedNewsSource.id,
                )
            )
        ).all()
    )
    fallback_ids = [
        news_item_id
        for image_urls, news_item_id in sources
        if not image_urls and news_item_id is not None
    ]
    fallback: dict[int, list[str]] = {}
    if fallback_ids:
        rows = await session.execute(
            select(m.NewsItem.id, m.NewsItem.image_urls, m.NewsItem.image_url)
            .where(m.NewsItem.id.in_(fallback_ids))
        )
        for item_id, image_urls, image_url in rows:
            candidates = image_urls or ([image_url] if image_url else [])
            fallback[item_id] = [
                url for url in candidates if isinstance(url, str) and url
            ]

    result: list[str] = []
    for image_urls, news_item_id in sources:
        candidates = image_urls or fallback.get(news_item_id, [])
        if isinstance(candidates, str):
            candidates = [candidates]
        for image_url in candidates:
            if isinstance(image_url, str) and image_url and image_url not in result:
                result.append(image_url)
    return result


async def count_news_by_topic(session: AsyncSession) -> dict[str, int]:
    result = await session.execute(
        select(m.Topic.code, func.count(m.NewsItem.id))
        .select_from(m.Topic)
        .outerjoin(m.NewsItem, m.NewsItem.topic_id == m.Topic.id)
        .group_by(m.Topic.id, m.Topic.code)
    )
    return {topic_code: count for topic_code, count in result.all()}


async def insert_grouped_news(
    session: AsyncSession,
    topic_code: str,
    fingerprint: str,
    title: str,
) -> int | None:
    topic_id = await session.scalar(
        select(m.Topic.id).where(m.Topic.code == topic_code)
    )
    if topic_id is None:
        raise ValueError(f"Unknown topic code: {topic_code}")

    created_at = utcnow()
    statement = mysql_insert(m.GroupedNews).values(
        topic_id=topic_id,
        fingerprint=fingerprint,
        title=title,
        status="fresh",
        created_at=created_at,
        expires_at=created_at + timedelta(hours=GROUPED_NEWS_TTL_HOURS),
    )
    result = await session.execute(statement.prefix_with("IGNORE"))
    if result.rowcount != 1:
        return None
    if result.lastrowid is None:
        raise RuntimeError("Grouped news insert completed without returning an id")
    return int(result.lastrowid)


async def attach_items_to_group(
    session: AsyncSession,
    item_ids: list[int],
    grouped_news_id: int,
) -> None:
    if not item_ids:
        return

    await session.execute(
        update(m.NewsItem)
        .where(m.NewsItem.id.in_(item_ids))
        .values(status="grouped", grouped_news_id=grouped_news_id)
    )


async def insert_grouped_news_source_data(
    session: AsyncSession,
    *,
    grouped_news_id: int,
    news_item_id: int | None,
    source_id: int | None,
    source_name: str,
    title: str,
    body: str | None,
    url: str | None,
    published_at,
    position: int,
    image_urls: list[str] | None = None,
) -> None:
    statement = mysql_insert(m.GroupedNewsSource).values(
        grouped_news_id=grouped_news_id,
        news_item_id=news_item_id,
        source_id=source_id,
        source_name=source_name,
        title=title,
        body=body,
        image_urls=image_urls,
        url=url,
        published_at=published_at,
        position=position,
        created_at=utcnow(),
    )
    await session.execute(statement.prefix_with("IGNORE"))


async def insert_grouped_news_source(
    session: AsyncSession,
    grouped_news_id: int,
    item: m.NewsItem,
    position: int = 0,
    source_name: str | None = None,
) -> None:
    if not source_name:
        source_name = await session.scalar(
            select(m.Source.display_name).where(m.Source.id == item.source_id)
        )
    if not source_name:
        source_name = await session.scalar(
            select(m.Source.code).where(m.Source.id == item.source_id)
        )
    await insert_grouped_news_source_data(
        session,
        grouped_news_id=grouped_news_id,
        news_item_id=item.id,
        source_id=item.source_id,
        source_name=source_name or str(item.source_id),
        title=item.title,
        body=item.body or item.snippet,
        url=item.url,
        published_at=item.published_at,
        position=position,
        image_urls=item.image_urls or ([item.image_url] if item.image_url else None),
    )


async def upsert_manual_grouped_news_source(
    session: AsyncSession,
    grouped_news_id: int,
    *,
    title: str,
    body: str,
) -> None:
    existing = await session.scalar(
        select(m.GroupedNewsSource)
        .where(
            m.GroupedNewsSource.grouped_news_id == grouped_news_id,
            m.GroupedNewsSource.news_item_id.is_(None),
            m.GroupedNewsSource.source_name == "Ручной черновик",
        )
        .order_by(m.GroupedNewsSource.id)
        .limit(1)
    )
    if existing is None:
        session.add(
            m.GroupedNewsSource(
                grouped_news_id=grouped_news_id,
                news_item_id=None,
                source_id=None,
                source_name="Ручной черновик",
                title=title,
                body=body,
                image_urls=None,
                url=None,
                published_at=None,
                position=0,
                created_at=utcnow(),
            )
        )
    else:
        existing.title = title
        existing.body = body
    await session.flush()


async def get_ripe_topics(session: AsyncSession) -> list[str]:
    now = utcnow()
    elapsed_seconds = func.timestampdiff(
        literal_column("SECOND"),
        m.Topic.last_collected_at,
        now,
    )
    statement = (
        select(m.Topic.code)
        .select_from(m.Topic)
        .join(m.ChannelTopic, m.ChannelTopic.topic_id == m.Topic.id)
        .join(m.Channel, m.Channel.id == m.ChannelTopic.channel_id)
        .join(m.ChannelSetting, m.ChannelSetting.channel_id == m.Channel.id)
        .where(m.Channel.status == "active")
        .group_by(m.Topic.id, m.Topic.code, m.Topic.last_collected_at)
        .having(
            or_(
                m.Topic.last_collected_at.is_(None),
                elapsed_seconds >= func.min(m.ChannelSetting.collect_interval_sec),
            )
        )
    )
    result = await session.scalars(statement)
    return list(result.all())


async def update_topic_last_collected(
    session: AsyncSession,
    topic_code: str,
) -> None:
    await session.execute(
        update(m.Topic)
        .where(m.Topic.code == topic_code)
        .values(last_collected_at=utcnow())
    )


async def update_topic_last_grouped(
    session: AsyncSession,
    topic_code: str,
) -> None:
    await session.execute(
        update(m.Topic)
        .where(m.Topic.code == topic_code)
        .values(last_grouped_at=utcnow())
    )


async def get_topic_last_grouped(
    session: AsyncSession,
    topic_code: str,
) -> datetime | None:
    return await session.scalar(
        select(m.Topic.last_grouped_at).where(m.Topic.code == topic_code)
    )


async def has_active_topic_channels(
    session: AsyncSession,
    topic_code: str,
) -> bool:
    count = await session.scalar(
        select(func.count(func.distinct(m.Channel.id)))
        .select_from(m.Topic)
        .join(m.ChannelTopic, m.ChannelTopic.topic_id == m.Topic.id)
        .join(m.Channel, m.Channel.id == m.ChannelTopic.channel_id)
        .join(m.ChannelSetting, m.ChannelSetting.channel_id == m.Channel.id)
        .where(
            m.Topic.code == topic_code,
            m.Channel.status == "active",
            m.ChannelSetting.sleep_enabled == 0,
        )
    )
    return bool(count)


async def delete_expired_news(session: AsyncSession) -> int:
    result = await session.execute(
        delete(m.NewsItem).where(m.NewsItem.expires_at < utcnow())
    )
    return result.rowcount or 0


async def delete_expired_grouped_news(session: AsyncSession) -> int:
    result = await session.execute(
        delete(m.GroupedNews).where(m.GroupedNews.expires_at < utcnow())
    )
    return result.rowcount or 0


async def delete_news_items(
    session: AsyncSession,
    item_ids: list[int],
) -> int:
    if not item_ids:
        return 0
    result = await session.execute(
        delete(m.NewsItem).where(m.NewsItem.id.in_(item_ids))
    )
    return result.rowcount or 0


async def delete_news_items_for_groups(
    session: AsyncSession,
    group_ids: list[int],
) -> int:
    if not group_ids:
        return 0
    result = await session.execute(
        delete(m.NewsItem).where(m.NewsItem.grouped_news_id.in_(group_ids))
    )
    return result.rowcount or 0


async def delete_expired_news_seen(session: AsyncSession) -> int:
    result = await session.execute(
        delete(m.NewsSeen).where(m.NewsSeen.expires_at < utcnow())
    )
    return result.rowcount or 0


async def delete_expired_grouped_news_buffer(session: AsyncSession) -> int:
    result = await session.execute(
        delete(m.GroupedNewsBuffer).where(
            m.GroupedNewsBuffer.expires_at < utcnow()
        )
    )
    return result.rowcount or 0


async def delete_expired_notification_log(session: AsyncSession) -> int:
    cutoff = utcnow() - timedelta(days=NOTIFICATION_LOG_TTL_DAYS)
    result = await session.execute(
        delete(m.NotificationLog).where(m.NotificationLog.created_at < cutoff)
    )
    return result.rowcount or 0


def add_notification_log(
    session: AsyncSession,
    *,
    client_id: int,
    kind: str,
    payload: dict | list | None = None,
    channel_id: int | None = None,
    created_at: datetime | None = None,
) -> None:
    session.add(
        m.NotificationLog(
            client_id=client_id,
            channel_id=channel_id,
            kind=kind,
            payload=payload,
            created_at=created_at or utcnow(),
        )
    )


async def delete_expired_image_cache(session: AsyncSession) -> int:
    cutoff = utcnow() - timedelta(days=IMAGE_CACHE_TTL_DAYS)
    result = await session.execute(
        delete(m.ImageCache).where(m.ImageCache.updated_at < cutoff)
    )
    return result.rowcount or 0


async def get_expired_grouped_news(
    session: AsyncSession,
    limit: int = TTL_CLEANUP_BATCH,
) -> list[m.GroupedNews]:
    if limit <= 0:
        return []
    now = utcnow()
    result = await session.scalars(
        select(m.GroupedNews)
        .where(m.GroupedNews.expires_at < now)
        .order_by(m.GroupedNews.expires_at.asc(), m.GroupedNews.id.asc())
        .limit(limit)
    )
    return list(result.all())


async def get_grouped_news_sources_bulk(
    session: AsyncSession,
    group_ids: list[int],
) -> list[m.GroupedNewsSource]:
    if not group_ids:
        return []
    result = await session.scalars(
        select(m.GroupedNewsSource)
        .where(m.GroupedNewsSource.grouped_news_id.in_(group_ids))
        .order_by(
            m.GroupedNewsSource.grouped_news_id.asc(),
            m.GroupedNewsSource.position.asc(),
            m.GroupedNewsSource.id.asc(),
        )
    )
    return list(result.all())


async def get_news_item_fallbacks(
    session: AsyncSession,
    item_ids: list[int],
) -> dict[int, dict]:
    if not item_ids:
        return {}
    rows = await session.execute(
        select(
            m.NewsItem.id,
            m.NewsItem.body,
            m.NewsItem.snippet,
            m.NewsItem.image_urls,
            m.NewsItem.image_url,
        ).where(m.NewsItem.id.in_(item_ids))
    )
    return {
        item_id: {
            "body": body,
            "snippet": snippet,
            "image_urls": image_urls,
            "image_url": image_url,
        }
        for item_id, body, snippet, image_urls, image_url in rows
    }


async def get_group_consumption_channel_ids(
    session: AsyncSession,
    group_ids: list[int],
) -> dict[int, set[int]]:
    if not group_ids:
        return {}
    rows = await session.execute(
        select(
            m.GroupedNewsConsumption.grouped_news_id,
            m.GroupedNewsConsumption.channel_id,
        ).where(m.GroupedNewsConsumption.grouped_news_id.in_(group_ids))
    )
    result: dict[int, set[int]] = {}
    for grouped_news_id, channel_id in rows:
        result.setdefault(grouped_news_id, set()).add(channel_id)
    return result


async def get_group_draft_channel_ids(
    session: AsyncSession,
    group_ids: list[int],
) -> dict[int, set[int]]:
    if not group_ids:
        return {}
    rows = await session.execute(
        select(m.Draft.grouped_news_id, m.Draft.channel_id).where(
            m.Draft.grouped_news_id.in_(group_ids)
        )
    )
    result: dict[int, set[int]] = {}
    for grouped_news_id, channel_id in rows:
        if grouped_news_id is None:
            continue
        result.setdefault(grouped_news_id, set()).add(channel_id)
    return result


async def get_active_topic_channels(
    session: AsyncSession,
    topic_ids: list[int],
) -> dict[int, list[dict]]:
    if not topic_ids:
        return {}
    owner_rank = _owner_member_rank_subquery()
    owner_member = aliased(m.ChannelMember)
    rows = await session.execute(
        select(
            m.ChannelTopic.topic_id,
            m.Channel.id,
            m.ChannelSetting.sleep_enabled,
            m.ChannelSetting.quiet_enabled,
            m.ChannelSetting.quiet_from,
            m.ChannelSetting.quiet_to,
            m.Client.timezone,
        )
        .join(m.Channel, m.Channel.id == m.ChannelTopic.channel_id)
        .outerjoin(
            m.ChannelSetting,
            m.ChannelSetting.channel_id == m.Channel.id,
        )
        .join(owner_rank, owner_rank.c.channel_id == m.Channel.id)
        .join(owner_member, owner_member.id == owner_rank.c.member_id)
        .join(m.Client, m.Client.id == owner_member.client_id)
        .where(
            m.ChannelTopic.topic_id.in_(topic_ids),
            m.Channel.status == "active",
        )
    )
    result: dict[int, list[dict]] = {}
    for row in rows:
        result.setdefault(row.topic_id, []).append(
            {
                "channel_id": row.id,
                "sleep_enabled": int(row.sleep_enabled or 0),
                "quiet_enabled": int(row.quiet_enabled or 0),
                "quiet_from": row.quiet_from,
                "quiet_to": row.quiet_to,
                "timezone": row.timezone,
            }
        )
    return result


async def insert_grouped_news_buffer(
    session: AsyncSession,
    rows: list[dict],
) -> int:
    if not rows:
        return 0
    statement = (
        mysql_insert(m.GroupedNewsBuffer)
        .values(rows)
        .prefix_with("IGNORE")
    )
    result = await session.execute(statement)
    return result.rowcount or 0


async def delete_grouped_news_by_ids(
    session: AsyncSession,
    group_ids: list[int],
) -> int:
    if not group_ids:
        return 0
    result = await session.execute(
        delete(m.GroupedNews).where(m.GroupedNews.id.in_(group_ids))
    )
    return result.rowcount or 0


def _fresh_grouped_news_for_channel(channel_id: int):
    existing_draft = (
        select(m.Draft.id)
        .where(
            m.Draft.channel_id == channel_id,
            m.Draft.grouped_news_id == m.GroupedNews.id,
        )
        .exists()
    )
    already_consumed = (
        select(m.GroupedNewsConsumption.id)
        .where(
            m.GroupedNewsConsumption.channel_id == channel_id,
            m.GroupedNewsConsumption.grouped_news_id == m.GroupedNews.id,
        )
        .exists()
    )
    return (
        select(m.GroupedNews)
        .join(m.ChannelTopic, m.ChannelTopic.topic_id == m.GroupedNews.topic_id)
        .where(
            m.ChannelTopic.channel_id == channel_id,
            m.GroupedNews.status == "fresh",
            m.GroupedNews.expires_at > utcnow(),
            ~existing_draft,
            ~already_consumed,
        )
    )


async def pick_fresh_grouped_news_batch(
    session: AsyncSession,
    channel_id: int,
    limit: int,
) -> list[m.GroupedNews]:
    if limit <= 0:
        return []
    result = await session.scalars(
        _fresh_grouped_news_for_channel(channel_id)
        .order_by(m.GroupedNews.created_at.asc(), m.GroupedNews.id.asc())
        .limit(limit)
    )
    return list(result.all())


async def pick_fresh_grouped_news(
    session: AsyncSession,
    channel_id: int,
) -> m.GroupedNews | None:
    groups = await pick_fresh_grouped_news_batch(session, channel_id, 1)
    return groups[0] if groups else None


async def count_fresh_grouped_news_for_channel(
    session: AsyncSession,
    channel_id: int,
) -> int:
    statement = _fresh_grouped_news_for_channel(channel_id).with_only_columns(
        func.count(m.GroupedNews.id)
    )
    count = await session.scalar(statement)
    return int(count or 0)


async def clear_generation_queue(
    session: AsyncSession,
    channel_id: int,
) -> int:
    statement = _fresh_grouped_news_for_channel(channel_id).with_only_columns(
        m.GroupedNews.id
    )
    group_ids = list((await session.scalars(statement)).all())
    if not group_ids:
        return 0

    now = utcnow()
    rows = [
        {
            "channel_id": channel_id,
            "grouped_news_id": grouped_news_id,
            "draft_id": None,
            "kind": "skipped",
            "consumed_at": now,
        }
        for grouped_news_id in group_ids
    ]
    await session.execute(
        mysql_insert(m.GroupedNewsConsumption)
        .values(rows)
        .prefix_with("IGNORE")
    )
    return len(group_ids)


async def get_channel_generation_diagnostics(
    session: AsyncSession,
    channel_id: int,
) -> dict:
    job = await session.scalar(
        select(m.Job).where(m.Job.channel_id == channel_id)
    )
    waiting = await count_fresh_grouped_news_for_channel(session, channel_id)
    last_collected_at, last_grouped_at = (
        await session.execute(
            select(
                func.max(m.Topic.last_collected_at),
                func.max(m.Topic.last_grouped_at),
            )
            .select_from(m.Topic)
            .join(m.ChannelTopic, m.ChannelTopic.topic_id == m.Topic.id)
            .where(m.ChannelTopic.channel_id == channel_id)
        )
    ).one()
    return {
        "job": job,
        "waiting": waiting,
        "last_collected_at": last_collected_at,
        "last_grouped_at": last_grouped_at,
    }


async def count_pending_drafts(session: AsyncSession, channel_id: int) -> int:
    count = await session.scalar(
        select(func.count(m.Draft.id)).where(
            m.Draft.channel_id == channel_id,
            m.Draft.status == "pending",
        )
    )
    return count or 0


async def mark_group_consumed(
    session: AsyncSession,
    channel_id: int,
    grouped_news_id: int,
    draft_id: int | None,
    *,
    kind: str = "draft",
) -> None:
    statement = (
        mysql_insert(m.GroupedNewsConsumption)
        .values(
            channel_id=channel_id,
            grouped_news_id=grouped_news_id,
            draft_id=draft_id,
            kind=kind,
            consumed_at=utcnow(),
        )
        .prefix_with("IGNORE")
    )
    await session.execute(statement)


async def create_draft(
    session: AsyncSession,
    channel_id: int,
    grouped_news_id: int | None,
    text: str,
    image_url: str | None = None,
    image_file_id: str | None = None,
    created_by_client_id: int | None = None,
    source: str = "generated",
    image_urls: list[str] | None = None,
    image_file_ids: list[str] | None = None,
    source_links: list[dict] | None = None,
    generation_meta: dict | None = None,
) -> int:
    drafts_limit = await session.scalar(
        select(m.ChannelSetting.drafts_limit)
        .where(m.ChannelSetting.channel_id == channel_id)
        .with_for_update()
    )
    if drafts_limit is None:
        # Serialize inserts for channels without a settings row as well.
        await session.scalar(
            select(m.Channel.id)
            .where(m.Channel.id == channel_id)
            .with_for_update()
        )
        drafts_limit = 50

    pending_count = await session.scalar(
        select(func.count(m.Draft.id))
        .where(
            m.Draft.channel_id == channel_id,
            m.Draft.status == "pending",
        )
        .with_for_update()
    )
    if (pending_count or 0) >= drafts_limit:
        raise DraftLimitExceeded(f"Pending draft limit reached for channel {channel_id}")

    normalized_image_urls = list(dict.fromkeys(image_urls or []))
    if image_url and image_url not in normalized_image_urls:
        normalized_image_urls.insert(0, image_url)
    normalized_image_file_ids = list(dict.fromkeys(image_file_ids or []))
    if image_file_id and image_file_id not in normalized_image_file_ids:
        normalized_image_file_ids.insert(0, image_file_id)

    draft = m.Draft(
        channel_id=channel_id,
        grouped_news_id=grouped_news_id,
        version=1,
        text=text,
        source_links=source_links,
        generation_meta=generation_meta,
        image_url=normalized_image_urls[0] if normalized_image_urls else None,
        image_urls=normalized_image_urls or None,
        image_file_id=normalized_image_file_ids[0] if normalized_image_file_ids else None,
        image_file_ids=normalized_image_file_ids or None,
        created_by_client_id=created_by_client_id,
        source=source,
        status="pending",
    )
    session.add(draft)
    await session.flush()
    if grouped_news_id is not None:
        await mark_group_consumed(
            session,
            channel_id=channel_id,
            grouped_news_id=grouped_news_id,
            draft_id=draft.id,
        )
    return draft.id


async def get_draft(
    session: AsyncSession,
    draft_id: int,
) -> m.Draft | None:
    return await session.scalar(
        select(m.Draft).where(m.Draft.id == draft_id)
    )


async def get_draft_context(
    session: AsyncSession,
    draft_id: int,
) -> dict | None:
    owner_rank = _owner_member_rank_subquery()
    owner_member = aliased(m.ChannelMember)
    statement = (
        select(m.Draft, m.Channel, m.Client)
        .join(m.Channel, m.Channel.id == m.Draft.channel_id)
        .outerjoin(owner_rank, owner_rank.c.channel_id == m.Channel.id)
        .outerjoin(owner_member, owner_member.id == owner_rank.c.member_id)
        .outerjoin(m.Client, m.Client.id == owner_member.client_id)
        .where(m.Draft.id == draft_id)
    )
    row = (await session.execute(statement)).first()
    if row is None:
        return None

    draft, channel, client = row
    return {
        "draft": draft,
        "channel": channel,
        "owner_client_id": client.id if client is not None else None,
        "owner_tg_user_id": client.tg_user_id if client is not None else None,
        "owner_chat_id": client.tg_chat_id if client is not None else None,
    }


async def get_draft_preview(
    session: AsyncSession,
    draft_id: int,
    client_id: int,
) -> m.DraftPreview | None:
    return await session.scalar(
        select(m.DraftPreview).where(
            m.DraftPreview.draft_id == draft_id,
            m.DraftPreview.client_id == client_id,
        )
    )


async def upsert_draft_preview(
    session: AsyncSession,
    draft_id: int,
    client_id: int,
    chat_id: int,
    message_id: int,
) -> None:
    statement = mysql_insert(m.DraftPreview).values(
        draft_id=draft_id,
        client_id=client_id,
        chat_id=chat_id,
        message_id=message_id,
        is_current=1,
    )
    await session.execute(
        statement.on_duplicate_key_update(
            chat_id=statement.inserted.chat_id,
            message_id=statement.inserted.message_id,
            is_current=1,
        )
    )

    owner_client_id = await session.scalar(
        select(m.ChannelMember.client_id)
        .join(m.Draft, m.Draft.channel_id == m.ChannelMember.channel_id)
        .where(
            m.Draft.id == draft_id,
            m.ChannelMember.role == "owner",
        )
        .order_by(m.ChannelMember.id)
        .limit(1)
    )
    if owner_client_id == client_id:
        await session.execute(
            update(m.Draft)
            .where(m.Draft.id == draft_id)
            .values(preview_message_id=message_id)
        )


async def list_draft_previews(
    session: AsyncSession,
    draft_id: int,
) -> list[m.DraftPreview]:
    result = await session.scalars(
        select(m.DraftPreview)
        .where(m.DraftPreview.draft_id == draft_id)
        .order_by(m.DraftPreview.id)
    )
    return list(result.all())


async def mark_previews_stale(
    session: AsyncSession,
    draft_id: int,
) -> None:
    await session.execute(
        update(m.DraftPreview)
        .where(
            m.DraftPreview.draft_id == draft_id,
            m.DraftPreview.is_current == 1,
        )
        .values(is_current=0)
    )


async def set_draft_preview_id(
    session: AsyncSession,
    draft_id: int,
    message_id: int,
    client_id: int | None = None,
    chat_id: int | None = None,
) -> None:
    draft_context = await session.execute(
        select(m.Draft.channel_id, m.ChannelMember.client_id, m.Client.tg_chat_id)
        .join(m.Channel, m.Channel.id == m.Draft.channel_id)
        .join(m.ChannelMember, m.ChannelMember.channel_id == m.Channel.id)
        .join(m.Client, m.Client.id == m.ChannelMember.client_id)
        .where(
            m.Draft.id == draft_id,
            m.ChannelMember.role == "owner",
        )
        .order_by(m.ChannelMember.id)
        .limit(1)
    )
    row = draft_context.first()
    if row is None:
        return

    _, owner_client_id, owner_chat_id = row
    preview_client_id = owner_client_id if client_id is None else client_id
    if chat_id is None and preview_client_id != owner_client_id:
        chat_id = await session.scalar(
            select(m.Client.tg_chat_id).where(m.Client.id == preview_client_id)
        )
        if chat_id is None:
            raise ValueError(f"Unknown client id: {preview_client_id}")
    preview_chat_id = owner_chat_id if chat_id is None else chat_id
    preview = await get_draft_preview(session, draft_id, preview_client_id)
    if preview is None:
        session.add(
            m.DraftPreview(
                draft_id=draft_id,
                client_id=preview_client_id,
                chat_id=preview_chat_id,
                message_id=message_id,
                is_current=1,
            )
        )
    else:
        preview.chat_id = preview_chat_id
        preview.message_id = message_id
        preview.is_current = 1

    if preview_client_id == owner_client_id:
        await session.execute(
            update(m.Draft)
            .where(m.Draft.id == draft_id)
            .values(preview_message_id=message_id)
        )


async def update_draft(
    session: AsyncSession,
    draft_id: int,
    text: str | None = None,
    image_url: str | None = None,
    image_file_id: str | None = None,
) -> None:
    values: dict[str, Any] = {"version": m.Draft.version + 1, "updated_at": utcnow()}
    if text is not None:
        values["text"] = text
    if image_url is not None:
        values["image_url"] = image_url
    if image_file_id is not None:
        values["image_file_id"] = image_file_id

    await session.execute(
        update(m.Draft)
        .where(m.Draft.id == draft_id, m.Draft.status == "pending")
        .values(**values)
    )


async def approve_draft_cas(
    session: AsyncSession,
    draft_id: int,
    client_id: int,
) -> bool:
    now = utcnow()
    result = await session.execute(
        update(m.Draft)
        .where(m.Draft.id == draft_id, m.Draft.status == "pending")
        .values(
            status="approved",
            decided_by_client_id=client_id,
            decided_at=now,
        )
    )
    return result.rowcount == 1


async def reject_draft_cas(
    session: AsyncSession,
    draft_id: int,
    client_id: int,
) -> bool:
    now = utcnow()
    result = await session.execute(
        update(m.Draft)
        .where(m.Draft.id == draft_id, m.Draft.status == "pending")
        .values(
            status="rejected",
            decided_by_client_id=client_id,
            decided_at=now,
        )
    )
    return result.rowcount == 1


async def update_draft_cas(
    session: AsyncSession,
    draft_id: int,
    text: str | None = None,
    image_file_id: str | None = None,
    image_file_ids: list[str] | None = None,
    image_urls: list[str] | None = None,
    generation_meta: dict | None = None,
) -> bool:
    values: dict[str, Any] = {
        "version": m.Draft.version + 1,
        "updated_at": utcnow(),
    }
    if text is not None:
        values["text"] = text
    if generation_meta is not None:
        values["generation_meta"] = generation_meta
    if image_file_ids is not None:
        normalized_file_ids = list(dict.fromkeys(image_file_ids))
        values["image_file_ids"] = normalized_file_ids or None
        values["image_file_id"] = normalized_file_ids[0] if normalized_file_ids else None
    elif image_file_id is not None:
        values["image_file_id"] = image_file_id
        values["image_file_ids"] = [image_file_id]
    if image_urls is not None:
        normalized_urls = list(dict.fromkeys(image_urls))
        values["image_urls"] = normalized_urls or None
        values["image_url"] = normalized_urls[0] if normalized_urls else None

    result = await session.execute(
        update(m.Draft)
        .where(m.Draft.id == draft_id, m.Draft.status == "pending")
        .values(**values)
    )
    return result.rowcount == 1


async def link_draft_to_grouped_news(
    session: AsyncSession,
    draft_id: int,
    grouped_news_id: int,
) -> bool:
    result = await session.execute(
        update(m.Draft)
        .where(m.Draft.id == draft_id, m.Draft.status == "pending")
        .values(
            grouped_news_id=grouped_news_id,
            updated_at=utcnow(),
        )
    )
    if result.rowcount != 1:
        return False

    channel_id = await session.scalar(
        select(m.Draft.channel_id).where(m.Draft.id == draft_id)
    )
    if channel_id is not None:
        await mark_group_consumed(
            session,
            channel_id=channel_id,
            grouped_news_id=grouped_news_id,
            draft_id=draft_id,
        )
    return True


async def set_draft_status(
    session: AsyncSession,
    draft_id: int,
    status: str,
    decided_by_client_id: int | None = None,
) -> None:
    values: dict[str, Any] = {"status": status}
    if status in {"approved", "rejected", "published"}:
        values["decided_at"] = utcnow()
        if decided_by_client_id is not None:
            values["decided_by_client_id"] = decided_by_client_id

    await session.execute(
        update(m.Draft).where(m.Draft.id == draft_id).values(**values)
    )


async def get_publication_by_draft(
    session: AsyncSession,
    draft_id: int,
) -> m.Publication | None:
    return await session.scalar(
        select(m.Publication).where(m.Publication.draft_id == draft_id)
    )


async def mark_publication_failed(
    session: AsyncSession,
    publication_id: int,
    error: str,
) -> None:
    await session.execute(
        update(m.Publication)
        .where(m.Publication.id == publication_id)
        .values(status="failed", error=error[:512])
    )


async def create_publication_sending(
    session: AsyncSession,
    draft_id: int,
    channel_id: int,
) -> int:
    existing = await get_publication_by_draft(session, draft_id)
    if existing is not None:
        if existing.status == "failed":
            await session.execute(
                update(m.Publication)
                .where(m.Publication.id == existing.id)
                .values(status="sending", error=None)
            )
        return existing.id

    publication = m.Publication(
        draft_id=draft_id,
        channel_id=channel_id,
        status="sending",
    )
    session.add(publication)
    await session.flush()
    return publication.id


async def mark_publication_sent(
    session: AsyncSession,
    publication_id: int,
    tg_message_id: int,
) -> None:
    publication = await session.scalar(
        select(m.Publication)
        .where(m.Publication.id == publication_id)
        .with_for_update()
    )
    if publication is None or publication.status == "sent":
        return

    published_at = utcnow()
    result = await session.execute(
        update(m.Publication)
        .where(m.Publication.id == publication_id, m.Publication.status != "sent")
        .values(
            status="sent",
            tg_message_id=tg_message_id,
            published_at=published_at,
        )
    )
    if result.rowcount != 1:
        return

    await session.execute(
        update(m.Channel)
        .where(m.Channel.id == publication.channel_id)
        .values(posts_count=m.Channel.posts_count + 1)
    )


async def fail_stale_publications(
    session: AsyncSession,
    older_than_minutes: int = 15,
) -> list[dict]:
    cutoff = utcnow() - timedelta(minutes=older_than_minutes)
    owner_rank = _owner_member_rank_subquery()
    owner_member = aliased(m.ChannelMember)
    result = await session.execute(
        select(
            m.Publication.id,
            m.Publication.draft_id,
            m.Publication.channel_id,
            m.Client.id.label("owner_client_id"),
            m.Client.tg_chat_id.label("owner_chat_id"),
        )
        .join(m.Channel, m.Channel.id == m.Publication.channel_id)
        .outerjoin(owner_rank, owner_rank.c.channel_id == m.Channel.id)
        .outerjoin(owner_member, owner_member.id == owner_rank.c.member_id)
        .outerjoin(m.Client, m.Client.id == owner_member.client_id)
        .where(
            m.Publication.status == "sending",
            m.Publication.created_at < cutoff,
        )
        .with_for_update()
    )
    rows = [dict(row._mapping) for row in result.all()]
    if not rows:
        return []

    publication_ids = [row["id"] for row in rows]
    await session.execute(
        update(m.Publication)
        .where(
            m.Publication.id.in_(publication_ids),
            m.Publication.status == "sending",
        )
        .values(status="failed", error="stale sending")
    )
    return rows


def _image_url_hash(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


async def get_cached_file_ids(
    session: AsyncSession,
    urls: list[str],
) -> dict[str, str]:
    if not urls:
        return {}
    url_hashes = {_image_url_hash(url): url for url in urls}
    result = await session.execute(
        select(m.ImageCache.url, m.ImageCache.tg_file_id).where(
            m.ImageCache.url_hash.in_(list(url_hashes))
        )
    )
    return {
        url: tg_file_id
        for url, tg_file_id in result.all()
        if url in urls
    }


async def store_image_file_id(
    session: AsyncSession,
    url: str,
    tg_file_id: str,
) -> None:
    statement = mysql_insert(m.ImageCache).values(
        url_hash=_image_url_hash(url),
        url=url,
        tg_file_id=tg_file_id,
    )
    statement = statement.on_duplicate_key_update(
        url=statement.inserted.url,
        tg_file_id=statement.inserted.tg_file_id,
        updated_at=utcnow(),
    )
    await session.execute(statement)


async def upsert_job(
    session: AsyncSession,
    channel_id: int,
    arq_job_id: str | None = None,
    status: str = "scheduled",
) -> int:
    statement = mysql_insert(m.Job).values(
        channel_id=channel_id,
        arq_job_id=arq_job_id,
        status=status,
    )
    statement = statement.on_duplicate_key_update(
        arq_job_id=statement.inserted.arq_job_id,
        status=statement.inserted.status,
        updated_at=utcnow(),
    )
    await session.execute(statement)

    job_id = await session.scalar(select(m.Job.id).where(m.Job.channel_id == channel_id))
    if job_id is None:
        raise RuntimeError("Job upsert completed without returning a job id")
    return job_id


async def get_channel_generation_info(
    session: AsyncSession,
    channel_id: int,
) -> dict | None:
    owner_rank = _owner_member_rank_subquery()
    owner_member = aliased(m.ChannelMember)
    result = await session.execute(
        select(
            m.Channel.id.label("channel_id"),
            m.ChannelSetting.generate_interval_sec,
            m.ChannelSetting.generate_batch_size,
            m.ChannelSetting.drafts_limit,
            m.ChannelSetting.mode,
            m.ChannelSetting.quiet_enabled,
            m.ChannelSetting.quiet_from,
            m.ChannelSetting.quiet_to,
            m.ChannelSetting.show_source_links,
            m.ChannelSetting.sleep_enabled,
            m.ChannelSetting.post_length,
            m.ChannelSetting.post_length_custom,
            m.Client.timezone.label("timezone"),
        )
        .select_from(m.Channel)
        .join(owner_rank, owner_rank.c.channel_id == m.Channel.id)
        .join(owner_member, owner_member.id == owner_rank.c.member_id)
        .join(m.Client, m.Client.id == owner_member.client_id)
        .join(m.ChannelSetting, m.ChannelSetting.channel_id == m.Channel.id)
        .where(
            m.Channel.id == channel_id,
            m.Channel.status == "active",
        )
    )
    row = result.first()
    return dict(row._mapping) if row is not None else None


async def get_channels_due_for_generation(
    session: AsyncSession,
) -> list[dict]:
    now = utcnow()
    owner_rank = _owner_member_rank_subquery()
    owner_member = aliased(m.ChannelMember)
    result = await session.execute(
        select(
            m.Channel.id.label("channel_id"),
            m.ChannelSetting.generate_interval_sec,
            m.ChannelSetting.generate_batch_size,
            m.ChannelSetting.drafts_limit,
            m.ChannelSetting.mode,
            m.ChannelSetting.quiet_enabled,
            m.ChannelSetting.quiet_from,
            m.ChannelSetting.quiet_to,
            m.ChannelSetting.show_source_links,
            m.ChannelSetting.sleep_enabled,
            m.ChannelSetting.post_length,
            m.ChannelSetting.post_length_custom,
            m.Client.timezone.label("timezone"),
        )
        .select_from(m.Channel)
        .join(owner_rank, owner_rank.c.channel_id == m.Channel.id)
        .join(owner_member, owner_member.id == owner_rank.c.member_id)
        .join(m.Client, m.Client.id == owner_member.client_id)
        .join(m.Job, m.Job.channel_id == m.Channel.id)
        .join(m.ChannelSetting, m.ChannelSetting.channel_id == m.Channel.id)
        .where(
            m.Channel.status == "active",
            m.ChannelSetting.sleep_enabled == 0,
            m.Job.status == "scheduled",
            or_(m.Job.next_run_at.is_(None), m.Job.next_run_at <= now),
        )
    )
    return [dict(row._mapping) for row in result.all()]


async def set_job_status(
    session: AsyncSession,
    channel_id: int,
    status: str,
    last_error: str | None = None,
    next_run_at: datetime | None = None,
    last_run_at: datetime | None = None,
    consecutive_failures: int | None = None,
    error_notified_at: datetime | None = None,
    reset_incident: bool = False,
) -> None:
    values: dict[str, Any] = {
        "channel_id": channel_id,
        "status": status,
    }
    optional_values = {
        "last_error": last_error,
        "next_run_at": next_run_at,
        "last_run_at": last_run_at,
        "consecutive_failures": consecutive_failures,
        "error_notified_at": error_notified_at,
    }
    values.update(
        {key: value for key, value in optional_values.items() if value is not None}
    )
    if reset_incident:
        values["consecutive_failures"] = 0
        values["last_error"] = None
        values["error_notified_at"] = None

    statement = mysql_insert(m.Job).values(**values)
    update_values = {
        key: statement.inserted[key] for key in values if key != "channel_id"
    }
    update_values["updated_at"] = utcnow()
    await session.execute(statement.on_duplicate_key_update(**update_values))


async def backfill_jobs(session: AsyncSession) -> int:
    result = await session.execute(
        select(m.Channel.id).where(
            m.Channel.status == "active",
            ~exists(select(m.Job.id).where(m.Job.channel_id == m.Channel.id)),
        )
    )
    channel_ids = [row[0] for row in result.all()]
    for channel_id in channel_ids:
        await upsert_job(session, channel_id, status="scheduled")
    return len(channel_ids)


__all__ = [
    "AccessDenied",
    "InviteInvalid",
    "ChannelAlreadyBound",
    "DraftLimitExceeded",
    "NewsItem",
    "NewsSource",
    "upsert_client",
    "get_client_timezone",
    "update_channel_identity",
    "mark_client_blocked",
    "get_channel_by_tg_id",
    "get_channel_by_id",
    "get_channel_owner",
    "get_channel_owner_chat_id",
    "get_channel_by_client_id",
    "get_channels_by_client_id",
    "get_channel_settings",
    "get_channel_member",
    "get_membership",
    "require_role",
    "list_client_channels",
    "add_member",
    "remove_member",
    "detach_channel",
    "set_member_flags",
    "create_invite",
    "consume_invite",
    "list_members",
    "list_notification_recipients",
    "list_owner_chat_ids",
    "list_publication_notification_chats",
    "count_pending_invite_uses",
    "revoke_invites",
    "set_active_channel",
    "resolve_active_channel",
    "get_active_channel",
    "bind_channel",
    "save_settings",
    "list_prompt_blocks",
    "get_prompt_block",
    "get_prompt_block_by_code",
    "create_custom_prompt_block",
    "deactivate_prompt_block",
    "get_channel_prompt_selection",
    "set_channel_prompt_block",
    "set_channel_topics",
    "TopicSelectionError",
    "get_channel_topic_codes",
    "get_channel_topics",
    "get_channel_primary_topic",
    "get_topic_by_code",
    "get_active_topics",
    "TOPIC_ALIASES",
    "resolve_topic_code",
    "create_topic",
    "upsert_source_topic",
    "remove_source_topic",
    "deactivate_source_topics_except",
    "list_topic_sources",
    "list_source_topics",
    "get_topic_rubrics",
    "upsert_news_item",
    "get_new_items",
    "get_recent_grouped_news",
    "get_grouped_news_by_fingerprint",
    "get_grouped_news_sources",
    "count_grouped_news_sources",
    "list_source_names",
    "get_grouped_news_image_urls",
    "get_grouped_news_sources_bulk",
    "get_news_item_fallbacks",
    "count_news_by_topic",
    "insert_grouped_news",
    "insert_grouped_news_source",
    "insert_grouped_news_source_data",
    "upsert_manual_grouped_news_source",
    "attach_items_to_group",
    "get_ripe_topics",
    "update_topic_last_collected",
    "update_topic_last_grouped",
    "has_active_topic_channels",
    "get_topic_last_grouped",
    "delete_expired_news",
    "delete_expired_grouped_news",
    "delete_news_items",
    "delete_news_items_for_groups",
    "delete_expired_news_seen",
    "delete_expired_grouped_news_buffer",
    "delete_expired_notification_log",
    "add_notification_log",
    "delete_expired_image_cache",
    "get_expired_grouped_news",
    "get_group_consumption_channel_ids",
    "get_group_draft_channel_ids",
    "get_active_topic_channels",
    "insert_grouped_news_buffer",
    "delete_grouped_news_by_ids",
    "pick_fresh_grouped_news",
    "pick_fresh_grouped_news_batch",
    "count_fresh_grouped_news_for_channel",
    "clear_generation_queue",
    "get_channel_generation_diagnostics",
    "count_pending_drafts",
    "mark_group_consumed",
    "create_draft",
    "get_draft",
    "get_draft_context",
    "get_draft_preview",
    "upsert_draft_preview",
    "list_draft_previews",
    "mark_previews_stale",
    "set_draft_preview_id",
    "update_draft",
    "approve_draft_cas",
    "reject_draft_cas",
    "update_draft_cas",
    "link_draft_to_grouped_news",
    "set_draft_status",
    "get_publication_by_draft",
    "mark_publication_failed",
    "create_publication_sending",
    "mark_publication_sent",
    "fail_stale_publications",
    "get_cached_file_ids",
    "store_image_file_id",
    "upsert_job",
    "get_channel_generation_info",
    "get_channels_due_for_generation",
    "set_job_status",
    "backfill_jobs",
]

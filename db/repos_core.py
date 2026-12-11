from datetime import datetime, time, timedelta
import secrets

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.ext.asyncio import AsyncSession

from db import models as m
from db.session import utcnow


NEWS_TTL_HOURS = 72
NEWS_SEEN_TTL_HOURS = 72
GROUPED_NEWS_TTL_HOURS = 12
GROUPED_NEWS_CANDIDATE_HOURS = 12
GROUPING_TRIGGER_N = 20
GROUPING_MAX_WAIT_SEC = 600
GROUPING_MAX_ITEMS = 60
GROUPING_EXISTING_LIMIT = 40
GROUPING_INDEX_MAX_GROUPS = 300
CUSTOM_TOPICS_LIMIT = 10
ROUTING_CANDIDATE_LIMIT = 20
EVENT_HISTORY_TTL_DAYS = 14
CONSUMPTION_JOURNAL_TTL_DAYS = 30
DRAFT_TTL_HOURS = 7 * 24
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


class SourceLimitExceeded(Exception):
    pass


class TopicSelectionError(ValueError):
    pass


CHANNEL_SOURCE_LIMIT = 5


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


def resolve_timezone_name(
    channel_timezone: str | None,
    client_timezone: str | None,
) -> str:
    return channel_timezone or client_timezone or "Europe/Moscow"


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
    generate_interval_sec: int | None = None,
    generate_batch_size: int | None = None,
    quiet_enabled: int | None = None,
    quiet_from: time | None = None,
    quiet_to: time | None = None,
    show_source_links: int | None = None,
    sleep_enabled: int | None = None,
    post_length: str | None = None,
    post_length_custom: int | None = None,
    clear_post_length_custom: bool = False,
) -> None:
    if generate_interval_sec is not None and not (
        120 <= generate_interval_sec <= 86400
    ):
        raise ValueError(
            "generate_interval_sec must be between 120 and 86400 seconds"
        )

    settings_values = {
        "mode": mode,
        "generate_interval_sec": generate_interval_sec,
        "generate_batch_size": generate_batch_size,
        "quiet_enabled": quiet_enabled,
        "quiet_from": quiet_from,
        "quiet_to": quiet_to,
        "show_source_links": show_source_links,
        "sleep_enabled": sleep_enabled,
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


_SETTINGS_UNSET = object()


async def get_channel_prompt_selection(
    session: AsyncSession,
    channel_id: int,
    settings_row=_SETTINGS_UNSET,
) -> dict:
    if settings_row is _SETTINGS_UNSET:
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


async def get_source_by_id(
    session: AsyncSession,
    source_id: int,
) -> m.Source | None:
    return await session.get(m.Source, source_id)


async def get_source_by_code(
    session: AsyncSession,
    code: str,
) -> m.Source | None:
    return await session.scalar(
        select(m.Source).where(m.Source.code == code)
    )


async def create_source(
    session: AsyncSession,
    *,
    code: str,
    display_name: str | None,
    kind: str,
    config: dict | None = None,
    poll_interval_sec: int = 120,
    is_enabled: int = 1,
) -> int:
    if kind not in ("site", "telegram", "tbd"):
        raise ValueError(f"Unknown source kind: {kind}")
    existing = await get_source_by_code(session, code)
    if existing is not None:
        if existing.kind != kind:
            raise ValueError(
                f"Source {code} already exists with kind {existing.kind}"
            )
        return existing.id
    result = await session.execute(
        mysql_insert(m.Source).values(
            code=code,
            display_name=display_name,
            kind=kind,
            config=config,
            poll_interval_sec=poll_interval_sec,
            is_enabled=is_enabled,
        )
    )
    source_id = result.lastrowid
    if source_id is None:
        source_id = await session.scalar(
            select(m.Source.id).where(m.Source.code == code)
        )
    if source_id is None:
        raise RuntimeError("Source insert completed without returning an id")
    return int(source_id)


async def list_channel_sources(
    session: AsyncSession,
    channel_id: int,
) -> list[dict]:
    result = await session.execute(
        select(m.ChannelSource, m.Source, m.TelegramSource)
        .join(m.Source, m.Source.id == m.ChannelSource.source_id)
        .outerjoin(
            m.TelegramSource,
            m.TelegramSource.source_id == m.Source.id,
        )
        .where(m.ChannelSource.channel_id == channel_id)
        .order_by(m.ChannelSource.id.asc())
    )
    return [
        {
            "channel_source": channel_source,
            "source": source,
            "telegram_source": telegram_source,
        }
        for channel_source, source, telegram_source in result.all()
    ]


async def count_source_channels(
    session: AsyncSession,
    source_id: int,
    *,
    exclude_channel_id: int | None = None,
) -> int:
    statement = select(func.count(m.ChannelSource.id)).where(
        m.ChannelSource.source_id == source_id
    )
    if exclude_channel_id is not None:
        statement = statement.where(
            m.ChannelSource.channel_id != exclude_channel_id
        )
    return int(await session.scalar(statement) or 0)


async def delete_source_if_unused(
    session: AsyncSession,
    source_id: int,
) -> bool:
    count = await count_source_channels(session, source_id)
    if count:
        return False
    result = await session.execute(
        delete(m.Source).where(m.Source.id == source_id)
    )
    return (result.rowcount or 0) > 0


async def create_telegram_source(
    session: AsyncSession,
    *,
    source_id: int,
    tg_channel_id: int,
    username: str | None = None,
    title: str | None = None,
    last_message_id: int | None = None,
    last_parsed_at: datetime | None = None,
    status: str = "active",
    error_count: int = 0,
    created_by_client_id: int | None = None,
) -> int:
    source = await session.get(m.Source, source_id)
    if source is None:
        raise ValueError(f"Unknown source id: {source_id}")

    row = m.TelegramSource(
        source_id=source_id,
        tg_channel_id=tg_channel_id,
        username=username,
        title=title,
        last_message_id=last_message_id,
        last_parsed_at=last_parsed_at,
        status=status,
        error_count=error_count,
        created_by_client_id=created_by_client_id,
    )
    session.add(row)
    await session.flush()
    return row.id


async def subscribe_channel_to_source(
    session: AsyncSession,
    channel_id: int,
    source_id: int,
    *,
    added_by_client_id: int | None = None,
) -> int:
    locked_channel_id = await session.scalar(
        select(m.Channel.id)
        .where(m.Channel.id == channel_id)
        .with_for_update()
    )
    if locked_channel_id is None:
        raise ValueError(f"Unknown channel id: {channel_id}")

    source = await session.get(m.Source, source_id)
    if source is None:
        raise ValueError(f"Unknown source id: {source_id}")

    existing = await session.scalar(
        select(m.ChannelSource).where(
            m.ChannelSource.channel_id == channel_id,
            m.ChannelSource.source_id == source_id,
        )
    )
    if existing is not None:
        if existing.is_enabled != 1:
            existing.is_enabled = 1
            await session.flush()
        return existing.id

    source_count = await session.scalar(
        select(func.count(m.ChannelSource.id)).where(
            m.ChannelSource.channel_id == channel_id
        )
    )
    if int(source_count or 0) >= CHANNEL_SOURCE_LIMIT:
        raise SourceLimitExceeded(
            f"Channel {channel_id} already has {CHANNEL_SOURCE_LIMIT} sources"
        )

    row = m.ChannelSource(
        channel_id=channel_id,
        source_id=source_id,
        added_by_client_id=added_by_client_id,
    )
    session.add(row)
    await session.flush()
    return row.id


async def unsubscribe_channel_from_source(
    session: AsyncSession,
    channel_id: int,
    source_id: int,
) -> bool:
    result = await session.execute(
        delete(m.ChannelSource).where(
            m.ChannelSource.channel_id == channel_id,
            m.ChannelSource.source_id == source_id,
        )
    )
    return (result.rowcount or 0) > 0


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

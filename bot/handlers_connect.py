import html
import logging
from urllib.parse import urlparse

from aiogram import Bot, F, Router, types
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext

from bot import channel_sync
from bot import menu as menu_ui
from bot.deps import session_factory
from bot.keyboards import (
    active_channel_keyboard,
    channel_card_keyboard,
    menu_back_keyboard,
    notification_settings_keyboard,
    topics_keyboard,
)
from bot.states import ConnectStates, SettingsStates, UnlinkStates
from bot.ui import safe_edit_text
from db import repos
from db.session import utcnow


logger = logging.getLogger(__name__)
router = Router()


def _notifications_text(
    channel_title: str,
    approvals: int,
    publications: int,
) -> str:
    return (
        "🔔 <b>Уведомления</b>\n"
        f"{menu_ui.format_hint('«' + html.escape(channel_title) + '»')}\n\n"
        f"{menu_ui.format_bullet('Согласования', 'включены' if approvals else 'выключены')}\n"
        f"{menu_ui.format_bullet('Публикации', 'включены' if publications else 'выключены')}\n\n"
        + menu_ui.format_hint(
            "Это личные настройки — они не меняют уведомления других участников."
        )
    )


def _normalize_channel_username(value: str | None) -> str | None:
    raw_value = (value or "").strip()
    if not raw_value:
        return None

    if raw_value.lower().startswith(("t.me/", "www.t.me/")):
        raw_value = "https://" + raw_value

    parsed_url = urlparse(raw_value)
    if parsed_url.scheme or parsed_url.netloc:
        if parsed_url.netloc.lower() not in {"t.me", "www.t.me"}:
            return None
        username = parsed_url.path.strip("/").split("/", 1)[0]
    else:
        if "/" in raw_value:
            return None
        username = raw_value

    username = username.strip().lstrip("@").lower()
    if not username or username.startswith("+") or username == "joinchat":
        return None
    return username


async def _bot_removed_from_channel(
    bot: Bot,
    tg_channel_id: int,
) -> tuple[bool, str | None]:
    """Return True only when Telegram confirms the bot is no longer in the channel."""
    try:
        member = await bot.get_chat_member(tg_channel_id, bot.id)
    except TelegramBadRequest as exc:
        error_text = str(exc).lower()
        if any(
            marker in error_text
            for marker in (
                "chat not found",
                "member not found",
                "user not found",
                "bot is not a member",
                "not a member",
            )
        ):
            return True, None
        logger.warning(
            "Не удалось проверить членство бота в канале %s: %s",
            tg_channel_id,
            exc,
        )
        return False, (
            "Не удалось проверить, удалён ли бот из канала. "
            "Попробуйте позже."
        )
    except Exception:
        logger.exception(
            "Не удалось проверить членство бота в канале %s",
            tg_channel_id,
        )
        return False, (
            "Не удалось проверить, удалён ли бот из канала. "
            "Попробуйте позже."
        )

    status = getattr(member, "status", None)
    if status in {ChatMemberStatus.LEFT, ChatMemberStatus.KICKED}:
        return True, None
    if getattr(member, "is_member", True) is False:
        return True, None
    return False, (
        "Бот всё ещё находится в канале. Сначала удалите бота из канала "
        "в Telegram, затем повторите попытку."
    )


def _channel_title(channel, chat=None) -> str:
    return (
        getattr(chat, "title", None)
        or channel.title
        or channel.username
        or str(channel.id)
    )


def _channel_username(channel, chat=None) -> str:
    username = getattr(chat, "username", None)
    if username:
        return f"@{username}"
    stored = (channel.username or "").strip()
    if not stored:
        return "—"
    return stored if stored.startswith("@") else f"@{stored}"


def _channel_card_text(
    channel,
    role: str | None,
    chat=None,
    *,
    is_active: bool,
) -> str:
    title = _channel_title(channel, chat)
    username = _channel_username(channel, chat)
    description = (getattr(chat, "description", None) or "").strip()
    if description:
        description_block = f"<blockquote>{html.escape(description)}</blockquote>"
    else:
        description_block = (
            "<blockquote>Описание не задано или недоступно.</blockquote>"
        )
    return (
        "📋 <b>Канал</b>\n"
        f"{menu_ui.format_hint('«' + html.escape(title) + '»')}\n\n"
        f"{menu_ui.format_bullet('Username', html.escape(username))}\n"
        f"{menu_ui.format_bullet('Статус', menu_ui.status_label(channel.status))}\n"
        f"{menu_ui.format_bullet('Роль', menu_ui.role_label(role))}\n"
        f"{menu_ui.format_bullet('Публикаций', str(channel.posts_count))}\n"
        f"{menu_ui.format_bullet('Текущий', 'да' if is_active else 'нет')}\n\n"
        f"{description_block}"
    )


async def _fetch_channel_chat(bot: Bot | None, channel):
    if bot is None:
        return None
    try:
        return await bot.get_chat(channel.tg_channel_id)
    except Exception:
        logger.info(
            "Не удалось получить описание канала %s",
            channel.id,
            exc_info=True,
        )
        return None


async def _refresh_channel_identity(channel, chat) -> None:
    if chat is None:
        return
    title = getattr(chat, "title", None)
    username_value = getattr(chat, "username", None)
    if not title and not username_value:
        return
    try:
        async with session_factory() as session:
            await repos.update_channel_identity(
                session,
                channel.id,
                title=title or channel.title,
                username=(
                    f"@{username_value}"
                    if username_value
                    else channel.username
                ),
            )
            await session.commit()
    except Exception:
        logger.exception(
            "Не удалось обновить данные канала %s",
            channel.id,
        )


async def _start_settings(
    message: types.Message,
    state: FSMContext,
    channel_id: int,
    channel_label: str,
) -> None:
    await state.set_state(SettingsStates.choosing_topics)

    async with session_factory() as session:
        topics = await repos.get_active_topics(session)
        active_codes = {topic.code for topic in topics}
        raw_codes = await repos.get_channel_topic_codes(session, channel_id)
        selected_codes = []
        for code in raw_codes:
            resolved = repos.resolve_topic_code(code)
            if resolved in active_codes and resolved not in selected_codes:
                selected_codes.append(resolved)
        if "all" in selected_codes:
            selected_codes = ["all"]
        await session.commit()

    await state.update_data(
        channel_id=channel_id,
        channel_label=channel_label,
        topics=selected_codes,
    )

    await message.answer(
        menu_ui.wizard_text(
            channel_label,
            "<b>Рубрики.</b> Выбери темы (можно несколько):",
        ),
        reply_markup=topics_keyboard(
            selected_codes=set(selected_codes),
            topics=topics,
            back_callback="menu:settings",
        ),
        parse_mode="HTML",
    )


@router.message(CommandStart(deep_link=True))
async def cmd_start_deep_link(
    message: types.Message,
    command: CommandObject,
    bot: Bot,
) -> None:
    payload = command.args or ""
    if not payload.startswith("inv_") or not payload[4:]:
        await message.answer("Ссылка недействительна или истекла")
        return

    owner_chat_id = None
    owner_member = None
    channel = None
    try:
        async with session_factory() as session:
            client_id = await repos.upsert_client(
                session,
                tg_user_id=message.from_user.id,
                tg_chat_id=message.chat.id,
                username=message.from_user.username,
                first_name=message.from_user.first_name,
            )
            channel_id = await repos.consume_invite(
                session,
                payload[4:],
                client_id,
            )
            channel = await repos.get_channel_by_id(session, channel_id)
            members = await repos.list_members(session, channel_id)
            owner_member = next(
                (member for member in members if member["role"] == "owner"),
                None,
            )
            if owner_member is not None:
                owner_chat_id = owner_member["client"].tg_chat_id
            if channel is None:
                await session.rollback()
                raise repos.InviteInvalid("Invited channel no longer exists")
            await session.commit()
    except repos.InviteInvalid:
        await message.answer("Ссылка недействительна или истекла")
        return

    channel_title = channel.title or channel.username or f"ID {channel.id}"
    await message.answer(f"Ты подключён к каналу «{channel_title}» как админ")

    if (
        owner_member is not None
        and owner_chat_id is not None
        and owner_chat_id != message.chat.id
    ):
        new_member = (
            f"@{message.from_user.username}"
            if message.from_user.username
            else f"ID {message.from_user.id}"
        )
        try:
            await bot.send_message(
                owner_chat_id,
                f"К каналу «{channel_title}» подключился администратор {new_member}.",
            )
        except Exception as exc:
            logger.info("Не удалось уведомить владельца о новом участнике: %s", exc)


@router.message(CommandStart(deep_link=False))
async def cmd_start(
    message: types.Message,
    state: FSMContext,
    bot: Bot | None = None,
) -> None:
    await state.clear()
    if bot is not None:
        await channel_sync.sync_active_channel_identity(
            bot,
            message.from_user,
            message.chat.id,
        )
    async with session_factory() as session:
        context = await menu_ui.load_menu_context(
            session,
            message.from_user,
            message.chat.id,
        )
        await session.commit()

    await message.answer(
        menu_ui.main_menu_text(context, message.from_user),
        reply_markup=menu_ui.main_menu_keyboard(context),
        parse_mode="HTML",
    )


@router.message(Command("connect"))
async def cmd_connect(
    message: types.Message,
    state: FSMContext,
    bot: Bot,
) -> None:
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=message.from_user.id,
            tg_chat_id=message.chat.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        await session.commit()

    bot_username = (await bot.get_me()).username
    bot_label = f"@{bot_username}" if bot_username else "меня"
    await state.update_data(client_id=client_id)
    await state.set_state(ConnectStates.waiting_username)
    await message.answer(
        "➕ <b>Подключение канала</b>\n"
        f"{menu_ui.format_hint('Шаг 1 из 2')}\n\n"
        f"Добавь {bot_label} администратором канала с правом публикации "
        "сообщений.\n\n"
        f"{menu_ui.format_hint('Затем пришли @username ПУБЛИЧНОГО канала.')}",
        reply_markup=menu_back_keyboard("menu:cabinet"),
        parse_mode="HTML",
    )


@router.message(ConnectStates.waiting_username)
async def process_channel_username(
    message: types.Message,
    state: FSMContext,
    bot: Bot,
) -> None:
    raw_input = (message.text or "").strip()
    parsed_url = urlparse(raw_input)
    if parsed_url.scheme in {"http", "https"} and parsed_url.netloc.lower() in {
        "t.me",
        "www.t.me",
    }:
        username = parsed_url.path.strip("/").split("/", 1)[0]
    else:
        username = raw_input.lstrip("@").strip()

    try:
        chat = await bot.get_chat("@" + username)
    except Exception:
        logger.exception("Не удалось получить Telegram-канал для username=%s", username)
        await message.answer(
            "Канал не найден. Проверь @username, он должен быть публичным."
        )
        return

    if chat.type != "channel":
        await message.answer("Это не канал.")
        return

    try:
        member = await bot.get_chat_member(chat.id, bot.id)
    except TelegramBadRequest as exc:
        if "member list is inaccessible" in str(exc).lower():
            await message.answer(
                "Не могу проверить права: Telegram не показывает список участников, "
                "пока бот не администратор. Сначала добавь меня администратором "
                "канала с правом публикации, затем пришли @username канала ещё раз."
            )
            return
        logger.exception("Не удалось проверить права бота в канале %s", chat.id)
        await message.answer(
            "Не удалось проверить права бота. Добавь меня администратором канала "
            "с правом публикации, затем пришли @username канала ещё раз."
        )
        return
    except Exception:
        logger.exception("Не удалось проверить права бота в канале %s", chat.id)
        await message.answer(
            "Не удалось проверить права бота. Добавь меня администратором канала "
            "с правом публикации, затем пришли @username канала ещё раз."
        )
        return

    can_post = member.status == "administrator" and bool(
        getattr(member, "can_post_messages", False)
    )
    if not can_post:
        await message.answer(
            "У меня нет права публиковать. Добавь меня администратором канала "
            "с правом публикации, затем пришли @username канала ещё раз."
        )
        return

    try:
        user_member = await bot.get_chat_member(
            chat.id,
            message.from_user.id,
        )
    except Exception:
        logger.exception(
            "Не удалось проверить права пользователя %s в канале %s",
            message.from_user.id,
            chat.id,
        )
        await message.answer(
            "Не удалось проверить твои права администратора канала. "
            "Попробуй ещё раз позже."
        )
        return

    if user_member.status not in {
        ChatMemberStatus.CREATOR,
        ChatMemberStatus.ADMINISTRATOR,
    }:
        await message.answer(
            "Привязывать канал может только его владелец или администратор. "
            "Попроси владельца канала выполнить /connect."
        )
        return

    data = await state.get_data()
    client_id = data["client_id"]

    async with session_factory() as session:
        try:
            channel_id = await repos.bind_channel(
                session,
                client_id,
                chat.id,
                username="@" + username,
                title=chat.title,
            )
        except repos.ChannelAlreadyBound:
            await message.answer(
                "Канал уже подключён к другому владельцу. "
                "Пусть он отвяжет его через /unlink."
            )
            await state.clear()
            return

        await repos.add_member(session, channel_id, client_id, role="owner")
        await repos.save_settings(
            session,
            channel_id,
            mode="manual",
            collect_interval_sec=120,
            generate_interval_sec=900,
        )
        try:
            await repos.set_active_channel(session, client_id, channel_id)
        except repos.AccessDenied:
            await session.rollback()
            await state.clear()
            await message.answer("Не удалось подтвердить права владельца канала.")
            return
        await repos.set_job_status(
            session,
            channel_id,
            status="scheduled",
            next_run_at=utcnow(),
        )
        await session.commit()

    channel_label = chat.title or "@" + username
    await state.update_data(channel_id=channel_id)
    await message.answer(
        "✅ <b>Канал подключён</b>\n"
        f"{menu_ui.format_hint('«' + html.escape(channel_label) + '»')}\n\n"
        "Канал выбран текущим. Теперь настроим рубрики.",
        parse_mode="HTML",
    )
    await _start_settings(message, state, channel_id, channel_label)


# Нельзя добавить админа по @username: Bot API не резолвит username в user_id,
# а бот не может написать пользователю первым. Поэтому приглашение — только deep-link.
@router.message(Command("invite"))
async def cmd_invite(message: types.Message, bot: Bot) -> None:
    access_denied = False
    invite_token = None
    channel = None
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
            response = "Сначала выбери канал через /list или подключи его через /connect."
        else:
            try:
                await repos.require_role(
                    session,
                    client_id,
                    channel.id,
                    roles=("owner",),
                )
            except repos.AccessDenied:
                access_denied = True
            if access_denied:
                await session.commit()
            else:
                invite_token = await repos.create_invite(
                    session,
                    channel.id,
                    created_by=client_id,
                )
                await session.commit()

    if access_denied:
        channel_label = channel.title or channel.username or str(channel.id)
        await message.answer(
            f"Канал «{channel_label}»: создавать приглашения может только владелец.",
            reply_markup=menu_back_keyboard("menu:cabinet"),
        )
        return
    if invite_token is None or channel is None:
        await message.answer(
            response,
            reply_markup=menu_back_keyboard("menu:cabinet"),
        )
        return

    channel_label = channel.title or channel.username or str(channel.id)
    bot_username = (await bot.get_me()).username
    if not bot_username:
        await message.answer(
            f"Канал «{channel_label}»: не удалось сформировать ссылку-приглашение."
        )
        return
    invite_link = f"https://t.me/{bot_username}?start=inv_{invite_token}"
    await message.answer(
        "✉️ <b>Приглашение в канал</b>\n"
        f"{menu_ui.format_hint('«' + html.escape(channel_label) + '»')}\n\n"
        f"<blockquote><code>{html.escape(invite_link)}</code></blockquote>\n\n"
        f"{menu_ui.format_hint('Ссылка одноразовая и действует 24 часа.')}",
        reply_markup=menu_back_keyboard("menu:cabinet"),
        parse_mode="HTML",
    )


@router.message(Command("members"))
async def cmd_members(message: types.Message) -> None:
    access_denied = False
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
            response = "Сначала выбери канал через /list или подключи его через /connect."
        else:
            try:
                await repos.require_role(
                    session,
                    client_id,
                    channel.id,
                    roles=("owner",),
                )
            except repos.AccessDenied:
                access_denied = True
            if access_denied:
                await session.commit()
            else:
                members = await repos.list_members(session, channel.id)
                pending_uses = await repos.count_pending_invite_uses(
                    session,
                    channel.id,
                )
                channel_title = channel.title or channel.username or str(channel.id)
                lines = [
                    "👥 <b>Участники канала</b>",
                    menu_ui.format_hint(
                        "«" + html.escape(channel_title) + "»"
                    ),
                    "",
                ]
                for index, member in enumerate(members, start=1):
                    client = member["client"]
                    username = (
                        f"@{member['username']}"
                        if member["username"]
                        else f"ID {client.tg_user_id}"
                    )
                    role = "владелец" if member["role"] == "owner" else "админ"
                    lines.append(
                        f"{index}. <b>{html.escape(username)}</b> — {role}"
                    )
                if pending_uses:
                    lines.extend(
                        [
                            "",
                            menu_ui.format_hint(
                                "Ожидают перехода по ссылке: "
                                f"{pending_uses}"
                            ),
                        ]
                    )
                response = "\n".join(lines)
                await session.commit()

    if access_denied:
        channel_label = channel.title or channel.username or str(channel.id)
        await message.answer(
            f"Канал «{channel_label}»: список участников доступен только владельцу.",
            reply_markup=menu_back_keyboard("menu:cabinet"),
        )
    else:
        await message.answer(
            response,
            reply_markup=menu_back_keyboard("menu:cabinet"),
            parse_mode="HTML",
        )


@router.message(Command("kick"))
async def cmd_kick(message: types.Message) -> None:
    selector = (message.text or "").split(maxsplit=1)
    if len(selector) < 2 or not selector[1].strip():
        await message.answer("Использование: /kick @username или /kick номер из /members")
        return
    selector_value = selector[1].strip().split()[0]

    access_denied = False
    result_message = ""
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
            result_message = "Сначала выбери канал через /list или подключи его через /connect."
        else:
            try:
                await repos.require_role(
                    session,
                    client_id,
                    channel.id,
                    roles=("owner",),
                )
            except repos.AccessDenied:
                access_denied = True
            if access_denied:
                await session.commit()
            else:
                members = await repos.list_members(session, channel.id)
                selected = None
                if selector_value.isdigit():
                    index = int(selector_value)
                    if 1 <= index <= len(members):
                        selected = members[index - 1]
                else:
                    username_key = selector_value.lstrip("@").casefold()
                    matches = [
                        member
                        for member in members
                        if (member["username"] or "").casefold() == username_key
                    ]
                    if len(matches) == 1:
                        selected = matches[0]
                    elif len(matches) > 1:
                        result_message = "Найдено несколько участников; укажи номер из /members."

                if selected is None and not result_message:
                    result_message = "Участник не найден. Проверь /members."
                elif selected is not None:
                    target = selected["client"]
                    if selected["role"] == "owner":
                        result_message = "Владельца канала удалить нельзя."
                    elif target.id == client_id:
                        result_message = "Нельзя удалить самого себя из канала."
                    else:
                        await repos.remove_member(session, channel.id, target.id)
                        result_message = f"Участник {selector_value} удалён из канала."
                await session.commit()

    if access_denied:
        channel_label = channel.title or channel.username or str(channel.id)
        await message.answer(
            f"Канал «{channel_label}»: удалять участников может только владелец."
        )
    elif channel is not None:
        channel_label = channel.title or channel.username or str(channel.id)
        await message.answer(f"Канал «{channel_label}»: {result_message}")
    else:
        await message.answer(result_message)


@router.message(Command("unlink"))
async def cmd_unlink(
    message: types.Message,
    state: FSMContext,
    bot: Bot | None = None,
) -> None:
    await state.clear()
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
            await message.answer(
                "🚪 <b>Отключение канала</b>\n\n"
                "У вас нет доступных каналов.",
                parse_mode="HTML",
            )
            return
        try:
            membership = await repos.require_role(
                session,
                client_id,
                channel.id,
                roles=("owner", "admin"),
            )
        except repos.AccessDenied:
            await session.commit()
            await message.answer(
                "Нет доступа к текущему каналу.",
            )
            return
        await session.commit()

    chat = await _fetch_channel_chat(bot, channel)
    await _refresh_channel_identity(channel, chat)
    await message.answer(
        _channel_card_text(
            channel,
            membership.role,
            chat,
            is_active=True,
        ),
        reply_markup=channel_card_keyboard(
            channel.id,
            membership.role,
        ),
        parse_mode="HTML",
    )


async def _start_unlink_confirmation(
    callback: types.CallbackQuery,
    state: FSMContext,
    channel_id: int,
    bot: Bot,
) -> None:
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=callback.from_user.id,
            tg_chat_id=callback.message.chat.id,
            username=callback.from_user.username,
            first_name=callback.from_user.first_name,
        )
        try:
            membership = await repos.require_role(
                session,
                client_id,
                channel_id,
                roles=("owner", "admin"),
            )
        except repos.AccessDenied:
            membership = None
        memberships = await repos.list_client_channels(session, client_id)
        membership_entry = next(
            (item for item in memberships if item["channel"].id == channel_id),
            None,
        )
        channel = membership_entry["channel"] if membership_entry else None
        await session.commit()

    if channel is None or membership is None:
        await callback.answer(
            "Канал не найден или нет доступа",
            show_alert=True,
        )
        return
    if not channel.username:
        await callback.answer(
            "У канала нет публичного username, подтвердить отключение "
            "этим способом нельзя.",
            show_alert=True,
        )
        return

    if membership.role == "owner":
        removed, reason = await _bot_removed_from_channel(
            bot,
            channel.tg_channel_id,
        )
        if not removed:
            await callback.answer(
                reason or "Сначала удалите бота из канала.",
                show_alert=True,
            )
            return

    await state.clear()
    await state.update_data(
        unlink_channel_id=channel.id,
        unlink_channel_title=(
            channel.title or channel.username or str(channel.id)
        ),
    )
    await state.set_state(UnlinkStates.waiting_confirmation)
    channel_title = channel.title or channel.username or str(channel.id)
    if membership.role == "owner":
        instructions = (
            "Бот удалён из канала. Для подтверждения пришлите username "
            f"канала (<code>{html.escape(channel.username)}</code>) или "
            "публичную ссылку <code>t.me/...</code>."
        )
    else:
        instructions = (
            "Вы покинете канал как администратор; сам бот останется в канале. "
            "Для подтверждения пришлите username канала "
            f"(<code>{html.escape(channel.username)}</code>) или публичную "
            "ссылку <code>t.me/...</code>."
        )
    await callback.message.answer(
        "🚪 <b>Отключение канала</b>\n"
        f"{menu_ui.format_hint('«' + html.escape(channel_title) + '»')}\n\n"
        f"{instructions}\n\n"
        f"{menu_ui.format_hint('Если username не совпадёт, сценарий завершится — запустите /unlink заново.')}",
        reply_markup=menu_back_keyboard(f"channel:view:{channel.id}"),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data.startswith("channel:unlink:"))
async def channel_unlink(
    callback: types.CallbackQuery,
    state: FSMContext,
    bot: Bot,
) -> None:
    try:
        channel_id = int(callback.data.split(":")[2])
    except (ValueError, IndexError):
        await callback.answer("Некорректный выбор", show_alert=True)
        return
    await _start_unlink_confirmation(callback, state, channel_id, bot)


@router.callback_query(F.data.startswith("unlink:select:"))
async def select_channel_to_unlink(
    callback: types.CallbackQuery,
    state: FSMContext,
    bot: Bot,
) -> None:
    try:
        channel_id = int(callback.data.split(":")[2])
    except (ValueError, IndexError):
        await callback.answer("Некорректный выбор", show_alert=True)
        return
    await _start_unlink_confirmation(callback, state, channel_id, bot)


@router.message(UnlinkStates.waiting_confirmation)
async def confirm_channel_unlink(
    message: types.Message,
    state: FSMContext,
    bot: Bot,
) -> None:
    data = await state.get_data()
    channel_id = data.get("unlink_channel_id")
    channel_title_hint = data.get("unlink_channel_title", "текущий канал")
    provided_username = _normalize_channel_username(message.text)

    if channel_id is None or provided_username is None:
        await state.clear()
        await message.answer(
            f"Канал «{channel_title_hint}»: username не совпал. "
            "Попытка не удалась; чтобы попробовать снова, запусти /unlink."
        )
        return

    role = None
    tg_channel_id = None
    channel_title = channel_title_hint
    access_denied = False
    username_matches = False

    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=message.from_user.id,
            tg_chat_id=message.chat.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        try:
            membership = await repos.require_role(
                session,
                client_id,
                channel_id,
                roles=("owner", "admin"),
            )
        except repos.AccessDenied:
            membership = None
        memberships = await repos.list_client_channels(session, client_id)
        membership_entry = next(
            (item for item in memberships if item["channel"].id == channel_id),
            None,
        )
        channel = membership_entry["channel"] if membership_entry else None
        access_denied = membership is None
        if channel is not None:
            channel_title = channel.title or channel.username or str(channel.id)
            tg_channel_id = channel.tg_channel_id
            username_matches = (
                _normalize_channel_username(channel.username) == provided_username
            )
        if membership is not None:
            role = membership.role
        await session.commit()

    if access_denied:
        await state.clear()
        await message.answer(f"Канал «{channel_title}»: нет доступа.")
        return
    if channel_id is None or not username_matches or role is None:
        await state.clear()
        await message.answer(
            f"Канал «{channel_title}»: username не совпал. "
            "Попытка не удалась; чтобы попробовать снова, запусти /unlink."
        )
        return

    if role == "owner":
        if tg_channel_id is None:
            await state.clear()
            await message.answer(
                f"Канал «{channel_title}»: не удалось определить канал. "
                "Запусти /unlink заново."
            )
            return
        removed, reason = await _bot_removed_from_channel(bot, tg_channel_id)
        if not removed:
            await message.answer(
                f"Канал «{channel_title}»: {reason or 'сначала удалите бота из канала.'} "
                "После удаления бота пришлите username канала ещё раз."
            )
            return

    channel_unlinked = False
    active_label = None
    was_active = False
    removed_label = channel_title

    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=message.from_user.id,
            tg_chat_id=message.chat.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        try:
            membership = await repos.require_role(
                session,
                client_id,
                channel_id,
                roles=("owner", "admin"),
            )
        except repos.AccessDenied:
            membership = None
        memberships = await repos.list_client_channels(session, client_id)
        membership_entry = next(
            (item for item in memberships if item["channel"].id == channel_id),
            None,
        )
        channel = membership_entry["channel"] if membership_entry else None

        if membership is None or channel is None:
            access_denied = True
        else:
            active_channel = await repos.resolve_active_channel(session, client_id)
            was_active = (
                active_channel is not None and active_channel.id == channel.id
            )
            removed_label = channel.title or channel.username or str(channel.id)
            if membership.role == "owner":
                await repos.detach_channel(session, channel.id)
            else:
                await repos.remove_member(session, channel.id, client_id)
            await session.flush()
            next_channel = await repos.resolve_active_channel(session, client_id)
            active_label = (
                next_channel.title or next_channel.username or str(next_channel.id)
                if next_channel is not None and was_active
                else None
            )
            channel_unlinked = True
        await session.commit()

    await state.clear()
    if access_denied:
        await message.answer(f"Канал «{channel_title}»: нет доступа.")
    elif channel_unlinked:
        response = f"Канал «{removed_label}» отключён."
        if active_label:
            response += f" Текущий канал: «{active_label}»."
        elif was_active:
            response += " Текущий канал не выбран; подключи канал через /connect."
        await message.answer(response)
    else:
        await message.answer(
            f"Канал «{channel_title}»: username не совпал. "
            "Попытка не удалась; чтобы попробовать снова, запусти /unlink."
        )


def _channel_list_text(
    channels: list,
    active_channel_id: int,
) -> str:
    active_channel = next(
        (channel for channel in channels if channel.id == active_channel_id),
        None,
    )
    active_title = (
        active_channel.title
        or active_channel.username
        or str(active_channel.id)
        if active_channel is not None
        else "не выбран"
    )
    return "\n".join(
        [
            "📋 <b>Мои каналы</b>",
            "",
            menu_ui.format_bullet(
                "Текущий",
                "«" + html.escape(active_title) + "»",
            ),
            menu_ui.format_bullet("Всего подключено", str(len(channels))),
            "",
            menu_ui.format_hint(
                "Нажмите на канал, чтобы открыть карточку и сделать его текущим."
            ),
        ]
    )


@router.message(Command("list"))
async def cmd_list(message: types.Message) -> None:
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=message.from_user.id,
            tg_chat_id=message.chat.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        memberships = await repos.list_client_channels(session, client_id)
        channels = [item["channel"] for item in memberships]
        active_channel = await repos.resolve_active_channel(session, client_id)
        await session.commit()

    if not channels or active_channel is None:
        await message.answer(
            "📋 <b>Мои каналы</b>\n\n"
            "У вас нет подключённых каналов.\n\n"
            f"{menu_ui.format_hint('Подключите канал через /connect или раздел «Личный кабинет».')}",
            reply_markup=menu_back_keyboard("menu:cabinet"),
            parse_mode="HTML",
        )
        return

    await message.answer(
        _channel_list_text(channels, active_channel.id),
        reply_markup=active_channel_keyboard(channels, active_channel.id),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("channel:view:"))
@router.callback_query(F.data.startswith("channel:activate:"))
async def open_channel_card(
    callback: types.CallbackQuery,
    state: FSMContext,
    bot: Bot,
) -> None:
    try:
        channel_id = int(callback.data.split(":")[2])
    except (ValueError, IndexError):
        await callback.answer("Некорректный выбор", show_alert=True)
        return

    await state.clear()
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=callback.from_user.id,
            tg_chat_id=callback.message.chat.id,
            username=callback.from_user.username,
            first_name=callback.from_user.first_name,
        )
        memberships = await repos.list_client_channels(session, client_id)
        entry = next(
            (
                item
                for item in memberships
                if item["channel"].id == channel_id
            ),
            None,
        )
        if entry is None:
            await session.commit()
            await callback.answer(
                "Канал не найден или нет доступа",
                show_alert=True,
            )
            return

        channel = entry["channel"]
        role = entry["role"]
        current_channel = await repos.resolve_active_channel(session, client_id)
        was_active = (
            current_channel is not None
            and current_channel.id == channel.id
        )
        if not was_active:
            try:
                await repos.set_active_channel(
                    session,
                    client_id,
                    channel.id,
                )
            except repos.AccessDenied:
                await session.rollback()
                await callback.answer(
                    "Нет доступа к каналу",
                    show_alert=True,
                )
                return
        await session.commit()

    chat = await _fetch_channel_chat(bot, channel)
    await _refresh_channel_identity(channel, chat)
    await safe_edit_text(callback.message, 
        _channel_card_text(
            channel,
            role,
            chat,
            is_active=True,
        ),
        reply_markup=channel_card_keyboard(channel.id, role),
        parse_mode="HTML",
    )
    await callback.answer(
        "Карточка канала"
        if was_active
        else f"Текущий канал: {_channel_title(channel, chat)}"
    )


@router.message(Command("settings"))
async def cmd_settings(
    message: types.Message,
    state: FSMContext,
    bot: Bot | None = None,
) -> None:
    await state.clear()
    if bot is not None:
        await channel_sync.sync_active_channel_identity(
            bot,
            message.from_user,
            message.chat.id,
        )
    async with session_factory() as session:
        context = await menu_ui.load_menu_context(
            session,
            message.from_user,
            message.chat.id,
        )
        await session.commit()

    if context["channel"] is None:
        await message.answer("Сначала подключи канал: /connect")
        return
    if context["role"] != "owner":
        channel_label = menu_ui.channel_label(context["channel"])
        await message.answer(
            f"Канал «{channel_label}»: изменять настройки может только владелец."
        )
        return

    await message.answer(
        menu_ui.settings_text(context),
        reply_markup=menu_ui.settings_keyboard(context),
        parse_mode="HTML",
    )


@router.message(Command("status"))
async def cmd_status(message: types.Message) -> None:
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=message.from_user.id,
            tg_chat_id=message.chat.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        timezone_name = await repos.get_client_timezone(session, client_id)
        channel = await repos.resolve_active_channel(session, client_id)
        access_denied = False
        membership = None
        if channel is not None:
            try:
                membership = await repos.require_role(session, client_id, channel.id)
            except repos.AccessDenied:
                access_denied = True
        if access_denied:
            await session.commit()
            channel_label = channel.title or channel.username or str(channel.id)
            status_text = (
                "📊 <b>Статус канала</b>\n\n"
                f"Канал «{html.escape(channel_label)}»: нет доступа. "
                "Обратитесь к владельцу."
            )
        elif channel is None:
            await session.commit()
            status_text = (
                "📊 <b>Статус канала</b>\n\n"
                "Сначала подключите канал: /connect"
            )
        else:
            channel_settings = await repos.get_channel_settings(session, channel.id)
            pending = await repos.count_pending_drafts(session, channel.id)
            mode = channel_settings.mode if channel_settings else "manual"
            collect_interval_sec = (
                channel_settings.collect_interval_sec if channel_settings else 120
            )
            generate_interval_sec = (
                channel_settings.generate_interval_sec if channel_settings else 900
            )
            generate_batch_size = (
                channel_settings.generate_batch_size
                if channel_settings
                else 5
            )
            drafts_limit = channel_settings.drafts_limit if channel_settings else 50
            prompt_selection = await repos.get_channel_prompt_selection(
                session,
                channel.id,
                channel_settings,
            )
            style_block = prompt_selection["style"]
            style_label = (
                html.escape(style_block.title)
                if style_block is not None
                else "не выбран"
            )
            persona_block = prompt_selection["persona"]
            persona_label = (
                html.escape(persona_block.title)
                if persona_block is not None
                else "не выбран"
            )
            emotion_block = prompt_selection["emotion"]
            emotion_label = (
                html.escape(emotion_block.title)
                if emotion_block is not None
                else "не выбраны"
            )
            show_source_links = (
                channel_settings.show_source_links if channel_settings else 0
            )
            sleep_enabled = (
                channel_settings.sleep_enabled if channel_settings else 0
            )
            approvals_notifications = (
                "включены" if membership.notify_approvals else "выключены"
            )
            publication_notifications = (
                "включены" if membership.notify_publications else "выключены"
            )
            diagnostics = await repos.get_channel_generation_diagnostics(
                session,
                channel.id,
            )
            job = diagnostics["job"]
            next_run_at = job.next_run_at if job is not None else None
            effective_batch = generate_batch_size if mode == "manual" else 1
            channel_label = channel.title or channel.username or str(channel.id)
            next_run_label = menu_ui.format_local_dt(
                next_run_at,
                timezone_name,
                empty="не запланирована",
            )
            collect_label = f"{collect_interval_sec} сек"
            generate_label = f"{generate_interval_sec} сек"
            batch_label = (
                f"{effective_batch} (настройка: {generate_batch_size})"
            )
            last_collected = menu_ui.format_local_dt(
                diagnostics["last_collected_at"],
                timezone_name,
            )
            last_grouped = menu_ui.format_local_dt(
                diagnostics["last_grouped_at"],
                timezone_name,
            )
            links_label = "✅ Показывать" if show_source_links else "❌ Не показывать"
            sleep_text = "включён" if sleep_enabled else "выключен"
            approvals_label = (
                "✅ включены"
                if approvals_notifications == "включены"
                else "❌ выключены"
            )
            publications_label = (
                "✅ включены"
                if publication_notifications == "включены"
                else "❌ выключены"
            )
            status_text = (
                "📊 <b>Статус канала</b>\n"
                f"{menu_ui.format_hint('«' + html.escape(channel_label) + '»')}\n\n"
                "<blockquote>"
                "🕒 <b>Следующая генерация</b>\n"
                f"{next_run_label}\n"
                f"📥 <b>Ожидает генерации:</b> {diagnostics['waiting']} · "
                f"📝 <b>Черновики:</b> {pending}/{drafts_limit}"
                "</blockquote>\n\n"
                "<b>Генерация</b>\n"
                f"{menu_ui.format_bullet('Статус', menu_ui.status_label(channel.status))}\n"
                f"{menu_ui.format_bullet('Режим', menu_ui.mode_label(mode))}\n"
                f"{menu_ui.format_bullet('Сбор по рубрике (общий)', collect_label)}\n"
                f"{menu_ui.format_bullet('Генерация', generate_label)}\n"
                f"{menu_ui.format_bullet('Черновиков за цикл', batch_label)}\n"
                f"{menu_ui.format_bullet('Последний сбор по рубрике', last_collected)}\n"
                f"{menu_ui.format_bullet('Группировка', last_grouped)}\n\n"
                "<b>Контент</b>\n"
                f"{menu_ui.format_bullet('Длина', menu_ui.post_length_label(channel_settings))}\n"
                f"{menu_ui.format_bullet('Структура', style_label)}\n"
                f"{menu_ui.format_bullet('Персона', persona_label)}\n"
                f"{menu_ui.format_bullet('Эмоции', emotion_label)}\n"
                f"{menu_ui.format_bullet('Ссылки на источники', links_label)}\n\n"
                "<b>Публикации</b>\n"
                f"{menu_ui.format_bullet('Сон', sleep_text)}\n"
                f"{menu_ui.format_bullet('Опубликовано', str(channel.posts_count))}\n"
                f"{menu_ui.format_bullet('Уведомления', f'согласования {approvals_label} · публикации {publications_label}')}"
            )
            await session.commit()

    await message.answer(
        status_text,
        reply_markup=menu_ui.status_keyboard(),
        parse_mode="HTML",
    )


@router.message(Command("notifications"))
async def cmd_notifications(message: types.Message) -> None:
    response = None
    keyboard = None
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
            response = "Сначала подключи канал: /connect"
        else:
            try:
                membership = await repos.require_role(
                    session,
                    client_id,
                    channel.id,
                    roles=("owner", "admin"),
                )
            except repos.AccessDenied:
                channel_title = (
                    channel.title or channel.username or str(channel.id)
                )
                response = (
                    f"Канал «{html.escape(channel_title)}»: "
                    "нет доступа. Обратитесь к владельцу."
                )
            else:
                channel_title = channel.title or channel.username or str(channel.id)
                approvals = membership.notify_approvals
                publications = membership.notify_publications
                response = _notifications_text(
                    channel_title,
                    approvals,
                    publications,
                )
                keyboard = notification_settings_keyboard(
                    approvals,
                    publications,
                    channel.id,
                )
        await session.commit()

    if keyboard is None:
        keyboard = menu_back_keyboard("menu:cabinet")
    await message.answer(response, reply_markup=keyboard, parse_mode="HTML")


@router.callback_query(F.data.startswith("notify:toggle:"))
async def toggle_notification(callback: types.CallbackQuery) -> None:
    try:
        _, _, raw_channel_id, flag = callback.data.split(":")
        channel_id = int(raw_channel_id)
        if flag not in {"approvals", "publications"}:
            raise ValueError
    except (ValueError, AttributeError):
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
        active_channel = await repos.resolve_active_channel(session, client_id)
        if active_channel is None or active_channel.id != channel_id:
            await session.commit()
            await callback.answer(
                "Текущий канал изменился. Открой /notifications заново.",
                show_alert=True,
            )
            return

        try:
            membership = await repos.require_role(
                session,
                client_id,
                channel_id,
                roles=("owner", "admin"),
            )
        except repos.AccessDenied:
            await session.commit()
            channel_label = active_channel.title or active_channel.username or str(active_channel.id)
            await callback.answer(
                f"Канал «{channel_label}»: нет доступа",
                show_alert=True,
            )
            return

        approvals = int(membership.notify_approvals)
        publications = int(membership.notify_publications)
        if flag == "approvals":
            approvals = 1 - int(bool(approvals))
            await repos.set_member_flags(
                session,
                channel_id,
                client_id,
                notify_approvals=approvals,
            )
        else:
            publications = 1 - int(bool(publications))
            await repos.set_member_flags(
                session,
                channel_id,
                client_id,
                notify_publications=publications,
            )

        channel_title = active_channel.title or active_channel.username or str(active_channel.id)
        response = _notifications_text(
            channel_title,
            approvals,
            publications,
        )
        keyboard = notification_settings_keyboard(
            approvals,
            publications,
            channel_id,
        )
        await session.commit()

    await safe_edit_text(callback.message, 
        response,
        reply_markup=keyboard,
        parse_mode="HTML",
    )
    changed_state = "включены" if (approvals if flag == "approvals" else publications) else "выключены"
    await callback.answer(f"Канал «{channel_title}»: уведомления {changed_state}")

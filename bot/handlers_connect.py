import logging
from urllib.parse import urlparse

from aiogram import Bot, F, Router, types
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext

from bot.deps import session_factory
from bot.keyboards import active_channel_keyboard, topics_keyboard
from bot.states import ConnectStates, SettingsStates, UnlinkStates
from db import repos


logger = logging.getLogger(__name__)
router = Router()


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


def _unlink_keyboard(channels: list) -> types.InlineKeyboardMarkup:
    rows = []
    for channel in channels:
        title = channel.title or channel.username or f"Канал {channel.id}"
        username = f" ({channel.username})" if channel.username else ""
        label = f"{title}{username}"[:64]
        rows.append(
            [
                types.InlineKeyboardButton(
                    text=label,
                    callback_data=f"unlink:select:{channel.id}",
                )
            ]
        )
    return types.InlineKeyboardMarkup(inline_keyboard=rows)


async def _start_settings(
    message: types.Message,
    state: FSMContext,
    channel_id: int,
    channel_label: str,
) -> None:
    await state.update_data(
        channel_id=channel_id,
        channel_label=channel_label,
    )
    await state.set_state(SettingsStates.choosing_topics)

    async with session_factory() as session:
        topics = await repos.get_active_topics(session)

    await message.answer(
        f"Настраиваем активный канал «{channel_label}». Выбери темы (можно несколько):",
        reply_markup=topics_keyboard(selected_codes=set(), topics=topics),
    )


@router.message(Command("start"))
async def cmd_start(message: types.Message) -> None:
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=message.from_user.id,
            tg_chat_id=message.chat.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        active_channel = await repos.get_active_channel(session, client_id)
        await session.commit()

    active_line = (
        f"Текущий канал: {active_channel.title or active_channel.username}.\n\n"
        if active_channel
        else ""
    )
    await message.answer(
        "🤖 TgAI — AI-ассистент для Telegram-канала\n\n"
        + active_line
        + "Собираю новости и помогаю готовить посты. В ручном режиме пришлю черновик "
        "на согласование, в автоматическом — опубликую пост сам.\n\n"
        "Основные команды:\n"
        "/connect — подключить канал и настроить темы и режим\n"
        "/settings — изменить настройки канала\n"
        "/status — состояние текущего канала и очередь черновиков\n"
        "/list — список каналов и выбор текущего\n"
        "/new_post — создать пост для текущего канала\n"
        "/notifications — вкл/выкл уведомления об автопостах\n"
        "/unlink — выбрать и отключить канал\n\n"
        "Чтобы начать, выбери /connect. Для подключения сначала добавь бота "
        "администратором канала с правом публикации."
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
        f"Сначала добавь {bot_label} администратором канала с правом публикации сообщений, "
        "затем пришли @username ПУБЛИЧНОГО канала."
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

        await repos.save_settings(
            session,
            channel_id,
            mode="manual",
            collect_interval_sec=60,
            generate_interval_sec=900,
        )
        await repos.set_active_channel(session, client_id, channel_id)
        await session.commit()

    channel_label = chat.title or "@" + username
    await state.update_data(channel_id=channel_id)
    await message.answer(
        f"Канал «{channel_label}» подключён и выбран текущим ✅ Теперь настроим его."
    )
    await _start_settings(message, state, channel_id, channel_label)


@router.message(Command("unlink"))
async def cmd_unlink(message: types.Message, state: FSMContext) -> None:
    await state.clear()
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=message.from_user.id,
            tg_chat_id=message.chat.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        channels = await repos.get_channels_by_client_id(session, client_id)
        await session.commit()

    if not channels:
        await message.answer("У тебя нет подключённых каналов.")
        return

    await message.answer(
        "Выбери канал, который хочешь отключить:",
        reply_markup=_unlink_keyboard(channels),
    )


@router.callback_query(F.data.startswith("unlink:select:"))
async def select_channel_to_unlink(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    try:
        channel_id = int(callback.data.split(":")[2])
    except (ValueError, IndexError):
        await callback.answer("Некорректный выбор", show_alert=True)
        return

    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=callback.from_user.id,
            tg_chat_id=callback.message.chat.id,
            username=callback.from_user.username,
            first_name=callback.from_user.first_name,
        )
        channels = await repos.get_channels_by_client_id(session, client_id)
        channel = next((item for item in channels if item.id == channel_id), None)
        await session.commit()

    if channel is None:
        await callback.answer("Канал не найден или нет доступа", show_alert=True)
        return
    if not channel.username:
        await callback.answer(
            "У канала нет публичного username, подтвердить отключение этим способом нельзя.",
            show_alert=True,
        )
        return

    await state.clear()
    await state.update_data(unlink_channel_id=channel.id)
    await state.set_state(UnlinkStates.waiting_confirmation)
    await callback.message.answer(
        f"Для подтверждения отключения канала «{channel.title or channel.username}» "
        f"пришли его username ({channel.username}) или публичную ссылку t.me. "
        "Если username не совпадёт, сценарий завершится — запусти /unlink заново."
    )
    await callback.answer()


@router.message(UnlinkStates.waiting_confirmation)
async def confirm_channel_unlink(
    message: types.Message,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    channel_id = data.get("unlink_channel_id")
    provided_username = _normalize_channel_username(message.text)

    if channel_id is None or provided_username is None:
        await state.clear()
        await message.answer(
            "Username не совпал. Попытка не удалась. Чтобы попробовать снова, "
            "запусти /unlink."
        )
        return

    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=message.from_user.id,
            tg_chat_id=message.chat.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        channels = await repos.get_channels_by_client_id(session, client_id)
        channel = next((item for item in channels if item.id == channel_id), None)

        if (
            channel is None
            or _normalize_channel_username(channel.username) != provided_username
        ):
            await session.commit()
            channel_unlinked = False
            active_label = None
        else:
            active_channel = await repos.get_active_channel(session, client_id)
            was_active = active_channel is not None and active_channel.id == channel.id
            removed_label = channel.title or channel.username or str(channel.id)
            active_label = (
                active_channel.title or active_channel.username or str(active_channel.id)
                if active_channel is not None and not was_active
                else None
            )
            await session.delete(channel)
            await session.flush()
            if was_active:
                remaining = await repos.get_channels_by_client_id(session, client_id)
                next_channel = remaining[0] if remaining else None
                await repos.set_active_channel(
                    session,
                    client_id,
                    next_channel.id if next_channel else None,
                )
                if next_channel is not None:
                    active_label = next_channel.title or next_channel.username
            await session.commit()
            channel_unlinked = True

    await state.clear()
    if channel_unlinked:
        response = f"Канал «{removed_label}» отключён."
        if active_label:
            response += f" Текущий канал: «{active_label}»."
        elif was_active:
            response += " Текущий канал не выбран; подключи канал через /connect."
        await message.answer(response)
    else:
        await message.answer(
            "Username не совпал. Попытка не удалась. Чтобы попробовать снова, "
            "запусти /unlink."
        )


def _channel_list_text(channels: list, active_channel_id: int) -> str:
    lines = ["Подключённые каналы (нажми, чтобы выбрать текущий):"]
    for channel in channels:
        marker = "▶️ " if channel.id == active_channel_id else "• "
        title = channel.title or "Без названия"
        username = channel.username or "без публичного username"
        lines.append(f"{marker}{title} — {username} — {channel.status}")
    return "\n".join(lines)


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
        channels = await repos.get_channels_by_client_id(session, client_id)
        active_channel = await repos.get_active_channel(session, client_id)
        await session.commit()

    if not channels or active_channel is None:
        await message.answer("У тебя нет подключённых каналов. Подключить: /connect")
        return

    await message.answer(
        _channel_list_text(channels, active_channel.id),
        reply_markup=active_channel_keyboard(channels, active_channel.id),
    )


@router.callback_query(F.data.startswith("channel:activate:"))
async def activate_channel(callback: types.CallbackQuery) -> None:
    try:
        channel_id = int(callback.data.split(":")[2])
    except (ValueError, IndexError):
        await callback.answer("Некорректный выбор", show_alert=True)
        return

    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=callback.from_user.id,
            tg_chat_id=callback.message.chat.id,
            username=callback.from_user.username,
            first_name=callback.from_user.first_name,
        )
        changed = await repos.set_active_channel(session, client_id, channel_id)
        channels = await repos.get_channels_by_client_id(session, client_id)
        active_channel = next((item for item in channels if item.id == channel_id), None)
        await session.commit()

    if not changed or active_channel is None:
        await callback.answer("Канал не найден или нет доступа", show_alert=True)
        return

    await callback.message.edit_text(
        _channel_list_text(channels, active_channel.id),
        reply_markup=active_channel_keyboard(channels, active_channel.id),
    )
    title = active_channel.title or active_channel.username or str(active_channel.id)
    await callback.answer(f"Текущий канал: {title}")


@router.message(Command("settings"))
async def cmd_settings(message: types.Message, state: FSMContext) -> None:
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=message.from_user.id,
            tg_chat_id=message.chat.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        channel = await repos.get_active_channel(session, client_id)
        await session.commit()

    if channel is None:
        await message.answer("Сначала подключи канал: /connect")
        return

    channel_label = channel.title or channel.username or str(channel.id)
    await _start_settings(message, state, channel.id, channel_label)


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
        channel = await repos.get_active_channel(session, client_id)
        if channel is None:
            await session.commit()
            status_text = "Сначала подключи канал: /connect"
        else:
            channel_settings = await repos.get_channel_settings(session, channel.id)
            pending = await repos.count_pending_drafts(session, channel.id)
            mode = channel_settings.mode if channel_settings else "manual"
            collect_interval_sec = (
                channel_settings.collect_interval_sec if channel_settings else 60
            )
            generate_interval_sec = (
                channel_settings.generate_interval_sec if channel_settings else 900
            )
            drafts_limit = channel_settings.drafts_limit if channel_settings else 10
            notifications = (
                "включены"
                if channel_settings and channel_settings.notify_publications
                else "выключены"
            )
            channel_label = channel.title or channel.username or str(channel.id)
            status_text = (
                f"Текущий канал: {channel_label}\n"
                f"Статус: {channel.status}\n"
                f"Режим: {mode}\n"
                f"Сбор: {collect_interval_sec} сек, генерация: "
                f"{generate_interval_sec} сек\n"
                f"Черновики: {pending}/{drafts_limit}\n"
                f"Опубликовано постов: {channel.posts_count}\n"
                f"Уведомления об автопостах: {notifications}"
            )
            await session.commit()

    await message.answer(status_text)


@router.message(Command("notifications"))
async def cmd_notifications(message: types.Message) -> None:
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=message.from_user.id,
            tg_chat_id=message.chat.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        channel = await repos.get_active_channel(session, client_id)
        if channel is None:
            response = "Сначала подключи канал: /connect"
        else:
            channel_settings = await repos.get_channel_settings(session, channel.id)
            if channel_settings is None:
                response = "Настройки канала не найдены. Повтори настройку через /settings."
            elif channel_settings.mode != "auto":
                response = (
                    f"Текущий канал: «{channel.title or channel.username}». "
                    "Уведомления об автопостах доступны только в режиме auto."
                )
            else:
                enabled = not bool(channel_settings.notify_publications)
                await repos.set_channel_notifications(session, channel.id, enabled)
                state_text = "включены" if enabled else "выключены"
                response = (
                    f"Текущий канал: «{channel.title or channel.username}». "
                    f"Уведомления об автопостах теперь {state_text}."
                )
        await session.commit()

    await message.answer(response)

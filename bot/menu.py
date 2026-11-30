import html

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.keyboards import menu_exit_button
from db import repos


MENU_MAIN = "menu:main"
MENU_CABINET = "menu:cabinet"
MENU_SETTINGS = "menu:settings"
MENU_CHANNEL = "menu:channel"

MENU_CABINET_CONNECT = "menu:cabinet:connect"
MENU_CABINET_LIST = "menu:cabinet:list"
MENU_CABINET_MEMBERS = "menu:cabinet:members"
MENU_CABINET_NOTIFICATIONS = "menu:cabinet:notifications"
MENU_CABINET_INVITE = "menu:cabinet:invite"
MENU_CABINET_LEAVE = "menu:cabinet:leave"

MENU_SETTINGS_WIZARD = "menu:settings:wizard"
MENU_SETTINGS_LENGTH = "menu:settings:length"
MENU_SETTINGS_STYLE = "menu:settings:style"
MENU_SETTINGS_PERSONA = "menu:settings:persona"
MENU_SETTINGS_EMOTIONS = "menu:settings:emotions"
MENU_SETTINGS_SLEEP = "menu:settings:sleep"
MENU_SETTINGS_UNLINK = "menu:settings:unlink"

MENU_CHANNEL_NEW_POST = "menu:channel:new_post"
MENU_CHANNEL_STATUS = "menu:channel:status"


def _button(
    text: str,
    callback_data: str,
) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=callback_data)


def _back_row(callback_data: str = MENU_MAIN) -> list[InlineKeyboardButton]:
    return [_button("← Назад", callback_data)]


def _exit_row() -> list[InlineKeyboardButton]:
    return [menu_exit_button()]


def channel_label(channel) -> str:
    return channel.title or channel.username or str(channel.id)


def role_label(role: str | None) -> str:
    return {
        "owner": "владелец",
        "admin": "администратор",
    }.get(role or "", "нет доступа")


def mode_label(mode: str | None) -> str:
    return "авто" if mode == "auto" else "ручной"


def status_label(status: str | None) -> str:
    return {
        "active": "активен",
        "paused_no_rights": "пауза: нет прав",
        "removed": "удалён",
        "deleted": "удалён",
    }.get(status or "", status or "неизвестно")


def _format_dt(value) -> str:
    return value.strftime("%d.%m %H:%M UTC") if value is not None else "—"


async def load_menu_context(session, user, chat_id: int) -> dict:
    client_id = await repos.upsert_client(
        session,
        tg_user_id=user.id,
        tg_chat_id=chat_id,
        username=user.username,
        first_name=user.first_name,
    )
    channel = await repos.resolve_active_channel(session, client_id)
    if channel is None:
        return {
            "client_id": client_id,
            "channel": None,
            "role": None,
            "settings": None,
            "pending": 0,
            "drafts_limit": 0,
            "next_run_at": None,
        }

    membership = await repos.get_membership(session, client_id, channel.id)
    settings = await repos.get_channel_settings(session, channel.id)
    pending = await repos.count_pending_drafts(session, channel.id)
    diagnostics = await repos.get_channel_generation_diagnostics(
        session,
        channel.id,
    )
    job = diagnostics["job"]
    return {
        "client_id": client_id,
        "channel": channel,
        "role": membership.role if membership is not None else None,
        "settings": settings,
        "pending": pending,
        "drafts_limit": (
            settings.drafts_limit if settings is not None else 50
        ),
        "next_run_at": job.next_run_at if job is not None else None,
    }


def main_menu_text(ctx: dict, user) -> str:
    channel = ctx["channel"]
    if channel is None:
        return (
            "🤖 <b>TgAI</b>\n\n"
            "Собираю новости, готовлю черновики и помогаю публиковать "
            "посты в Telegram-каналах.\n\n"
            "Сейчас у вас нет подключённого канала. Нажмите «Подключить канал» — "
            "после этого станут доступны настройки и создание постов."
        )

    settings = ctx["settings"]
    mode = settings.mode if settings is not None else "manual"
    return (
        "🤖 <b>TgAI</b>\n\n"
        f"Текущий канал: «{html.escape(channel_label(channel))}»\n"
        f"Роль: {role_label(ctx['role'])}\n"
        f"Статус: {status_label(channel.status)}\n"
        f"Режим: {mode_label(mode)}\n"
        f"Черновики: {ctx['pending']}/{ctx['drafts_limit']}\n"
        f"Следующая генерация: {_format_dt(ctx['next_run_at'])}\n\n"
        "Управляйте каналом, контентом и публикациями."
    )


def cabinet_text(ctx: dict, user) -> str:
    channel = ctx["channel"]
    if channel is None:
        return (
            "👤 <b>Личный кабинет</b>\n\n"
            "Канал не выбран. Подключите канал, чтобы управлять настройками "
            "и участниками."
        )

    username = f"@{user.username}" if getattr(user, "username", None) else f"ID {user.id}"
    return (
        "👤 <b>Личный кабинет</b>\n\n"
        f"Пользователь: {html.escape(username)}\n"
        f"Текущий канал: «{html.escape(channel_label(channel))}»\n"
        f"Роль: {role_label(ctx['role'])}\n"
        f"Черновики: {ctx['pending']}/{ctx['drafts_limit']}\n\n"
        "Здесь можно подключить новый канал, выбрать текущий и посмотреть "
        "участников."
    )


def settings_text(ctx: dict) -> str:
    channel = ctx["channel"]
    return (
        "⚙️ <b>Настройки канала</b>\n\n"
        f"Канал: «{html.escape(channel_label(channel))}»\n"
        "Выберите, что настроить: оформление и стиль поста, темы и "
        "расписание, режим сна или отключение канала."
    )


def channel_text(ctx: dict) -> str:
    channel = ctx["channel"]
    settings = ctx["settings"]
    mode = settings.mode if settings is not None else "manual"
    return (
        "📝 <b>Канал</b>\n\n"
        f"Канал: «{html.escape(channel_label(channel))}»\n"
        f"Режим: {mode_label(mode)}\n"
        f"Черновики: {ctx['pending']}/{ctx['drafts_limit']}\n\n"
        "Здесь можно создать новый пост и посмотреть состояние канала."
    )


def main_menu_keyboard(ctx: dict) -> InlineKeyboardMarkup:
    channel = ctx["channel"]
    role = ctx["role"]
    rows: list[list[InlineKeyboardButton]] = [
        [_button("👤 Личный кабинет", MENU_CABINET)],
    ]
    if role == "owner" and channel is not None:
        rows.append([_button("⚙️ Настройки", MENU_SETTINGS)])
    if channel is not None:
        rows.append([_button("📝 Канал", MENU_CHANNEL)])
    if channel is None:
        rows.append([_button("➕ Подключить канал", MENU_CABINET_CONNECT)])
    rows.append(_exit_row())
    return InlineKeyboardMarkup(inline_keyboard=rows)


def cabinet_keyboard(ctx: dict) -> InlineKeyboardMarkup:
    channel = ctx["channel"]
    role = ctx["role"]
    rows: list[list[InlineKeyboardButton]] = [
        [_button("➕ Подключить канал", MENU_CABINET_CONNECT)],
        [_button("📋 Мои каналы", MENU_CABINET_LIST)],
    ]
    if role == "owner" and channel is not None:
        rows.append([_button("⚙️ Настройки канала", MENU_SETTINGS)])
        rows.append([_button("👥 Участники", MENU_CABINET_MEMBERS)])
    if channel is not None:
        rows.append([_button("🔔 Уведомления", MENU_CABINET_NOTIFICATIONS)])
    if role == "owner" and channel is not None:
        rows.append([_button("✉️ Пригласить администратора", MENU_CABINET_INVITE)])
    if role == "admin" and channel is not None:
        rows.append([_button("🚪 Покинуть канал", MENU_CABINET_LEAVE)])
    rows.append(_back_row(MENU_MAIN))
    rows.append(_exit_row())
    return InlineKeyboardMarkup(inline_keyboard=rows)


def settings_keyboard(ctx: dict) -> InlineKeyboardMarkup:
    settings = ctx["settings"]
    sleep_enabled = bool(settings.sleep_enabled) if settings is not None else False
    sleep_label = (
        "😴 Режим сна: включён"
        if sleep_enabled
        else "😴 Режим сна: выключен"
    )
    rows = [
        [_button("📏 Длина поста", MENU_SETTINGS_LENGTH)],
        [_button("🎨 Стиль", MENU_SETTINGS_STYLE)],
        [_button("🗣 Персона", MENU_SETTINGS_PERSONA)],
        [_button("🎭 Эмоции", MENU_SETTINGS_EMOTIONS)],
        [_button("📚 Темы и расписание", MENU_SETTINGS_WIZARD)],
        [_button(sleep_label, MENU_SETTINGS_SLEEP)],
        [_button("🚪 Отключить канал", MENU_SETTINGS_UNLINK)],
        _back_row(MENU_CABINET),
        _exit_row(),
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def channel_keyboard(ctx: dict) -> InlineKeyboardMarkup:
    rows = [
        [_button("✍️ Создать пост", MENU_CHANNEL_NEW_POST)],
        [_button("📊 Статус канала", MENU_CHANNEL_STATUS)],
        _back_row(MENU_MAIN),
        _exit_row(),
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


__all__ = [
    "MENU_MAIN",
    "MENU_CABINET",
    "MENU_SETTINGS",
    "MENU_CHANNEL",
    "MENU_CABINET_CONNECT",
    "MENU_CABINET_LIST",
    "MENU_CABINET_MEMBERS",
    "MENU_CABINET_NOTIFICATIONS",
    "MENU_CABINET_INVITE",
    "MENU_CABINET_LEAVE",
    "MENU_SETTINGS_WIZARD",
    "MENU_SETTINGS_LENGTH",
    "MENU_SETTINGS_STYLE",
    "MENU_SETTINGS_PERSONA",
    "MENU_SETTINGS_EMOTIONS",
    "MENU_SETTINGS_SLEEP",
    "MENU_SETTINGS_UNLINK",
    "MENU_CHANNEL_NEW_POST",
    "MENU_CHANNEL_STATUS",
    "channel_label",
    "load_menu_context",
    "main_menu_text",
    "cabinet_text",
    "settings_text",
    "channel_text",
    "main_menu_keyboard",
    "cabinet_keyboard",
    "settings_keyboard",
    "channel_keyboard",
]

import html
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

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
MENU_CHANNEL_SLEEP = "menu:channel:sleep"

TAGLINE = (
    "Главное меню TgAI — бота для авторов и редакций Telegram-каналов: "
    "собирает новости, готовит черновики и публикует посты под вашим "
    "контролем."
)

POST_LENGTH_LABELS = {
    "short": "короткий — до 400 символов",
    "medium": "средний — до 800 символов",
    "long": "длинный — до 1600 символов",
}
STYLE_LABELS = {
    "news": "новостной",
    "digest": "выжимка",
    "mixed": "смешанный",
    "custom": "свой",
}
DEFAULT_TIMEZONE = "Europe/Moscow"


def _button(
    text: str,
    callback_data: str,
) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=callback_data)


def _back_row(callback_data: str = MENU_MAIN) -> list[InlineKeyboardButton]:
    return [_button("← Назад", callback_data)]


def _exit_row() -> list[InlineKeyboardButton]:
    return [menu_exit_button()]


def format_bullet(label: str, value: str) -> str:
    return f"• <b>{label}:</b> {value}"


def format_hint(text: str) -> str:
    return f"<i>{text}</i>"


def wizard_text(channel_name: str, step: str) -> str:
    return (
        "⚙️ <b>Темы и расписание</b>\n"
        f"{format_hint('«' + html.escape(channel_name) + '»')}\n\n"
        f"{step}"
    )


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


def sleep_label(settings) -> str:
    enabled = bool(settings.sleep_enabled) if settings is not None else False
    return "включён" if enabled else "выключен"


def post_length_label(settings) -> str:
    post_length = getattr(settings, "post_length", None) or "medium"
    if post_length == "custom":
        custom = getattr(settings, "post_length_custom", None)
        if custom:
            return f"свой — {custom} символов"
        return "свой"
    return POST_LENGTH_LABELS.get(post_length, post_length)


def _timezone_label(local: datetime, timezone_name: str) -> str:
    if timezone_name == DEFAULT_TIMEZONE:
        return "МСК"
    if timezone_name == "UTC":
        return "UTC"
    offset = local.utcoffset()
    if offset is None:
        return timezone_name
    total_minutes = int(offset.total_seconds()) // 60
    sign = "+" if total_minutes >= 0 else "-"
    hours, minutes = divmod(abs(total_minutes), 60)
    return f"UTC{sign}{hours:02d}:{minutes:02d}"


def format_local_dt(
    value: datetime | None,
    timezone_name: str | None = None,
    *,
    empty: str = "—",
) -> str:
    if value is None:
        return empty
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    name = timezone_name or DEFAULT_TIMEZONE
    try:
        tz = ZoneInfo(name)
    except Exception:
        name = DEFAULT_TIMEZONE
        tz = ZoneInfo(DEFAULT_TIMEZONE)
    local = value.astimezone(tz)
    return f"{local.strftime('%d.%m в %H:%M')} ({_timezone_label(local, name)})"


def _next_run_block(ctx: dict) -> str:
    next_run = format_local_dt(
        ctx["next_run_at"],
        ctx.get("timezone"),
        empty="не запланирована",
    )
    return (
        "<blockquote>🕒 <b>Следующая генерация</b>\n"
        f"{next_run}</blockquote>"
    )


def _prompt_titles(ctx: dict) -> tuple[str, str, str]:
    settings = ctx.get("settings")
    selection = ctx.get("prompt_selection") or {}

    style_block = selection.get("style")
    if style_block is not None:
        style = html.escape(style_block.title)
    else:
        style_code = getattr(settings, "post_style", None) or "news"
        style = STYLE_LABELS.get(style_code, style_code)

    persona_block = selection.get("persona")
    persona = (
        html.escape(persona_block.title)
        if persona_block is not None
        else "не выбран"
    )
    emotion_block = selection.get("emotion")
    emotion = (
        html.escape(emotion_block.title)
        if emotion_block is not None
        else "не выбраны"
    )
    return style, persona, emotion


async def load_menu_context(session, user, chat_id: int) -> dict:
    client_id = await repos.upsert_client(
        session,
        tg_user_id=user.id,
        tg_chat_id=chat_id,
        username=user.username,
        first_name=user.first_name,
    )
    timezone_name = await repos.get_client_timezone(session, client_id)
    channel = await repos.resolve_active_channel(session, client_id)
    if channel is None:
        return {
            "client_id": client_id,
            "channel": None,
            "role": None,
            "settings": None,
            "prompt_selection": None,
            "pending": 0,
            "drafts_limit": 0,
            "next_run_at": None,
            "timezone": timezone_name,
        }

    membership = await repos.get_membership(session, client_id, channel.id)
    settings = await repos.get_channel_settings(session, channel.id)
    selection = await repos.get_channel_prompt_selection(session, channel.id)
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
        "prompt_selection": selection,
        "pending": pending,
        "drafts_limit": (
            settings.drafts_limit if settings is not None else 50
        ),
        "next_run_at": job.next_run_at if job is not None else None,
        "timezone": timezone_name,
    }


def main_menu_text(ctx: dict, user) -> str:
    channel = ctx["channel"]
    if channel is None:
        return (
            "🤖 <b>TgAI</b>\n"
            f"{format_hint(TAGLINE)}\n\n"
            f"{format_bullet('Канал', 'нет подключённого канала')}\n\n"
            "<blockquote>🚀 Нажмите «Подключить канал» — настроим темы, "
            "расписание и оформление.</blockquote>"
        )

    settings = ctx["settings"]
    mode = settings.mode if settings is not None else "manual"
    drafts = f"{ctx['pending']} из {ctx['drafts_limit']}"
    return (
        "🤖 <b>TgAI</b>\n"
        f"{format_hint(TAGLINE)}\n\n"
        f"{format_bullet('Канал', '«' + html.escape(channel_label(channel)) + '»')}\n"
        f"{format_bullet('Роль', role_label(ctx['role']))}\n"
        f"{format_bullet('Режим', mode_label(mode))}\n"
        f"{format_bullet('Черновики', drafts)}\n\n"
        f"{_next_run_block(ctx)}\n\n"
        f"{format_hint('Выберите раздел ниже ↓')}"
    )


def cabinet_text(ctx: dict, user) -> str:
    channel = ctx["channel"]
    username = (
        f"@{user.username}"
        if getattr(user, "username", None)
        else f"ID {user.id}"
    )
    if channel is None:
        return (
            "👤 <b>Личный кабинет</b>\n\n"
            f"{format_bullet('Пользователь', html.escape(username))}\n"
            f"{format_bullet('Канал', 'не выбран')}\n\n"
            "<blockquote>Подключите канал, чтобы управлять настройками, "
            "участниками и публикациями.</blockquote>"
        )

    drafts = f"{ctx['pending']} из {ctx['drafts_limit']}"
    return (
        "👤 <b>Личный кабинет</b>\n\n"
        f"{format_bullet('Пользователь', html.escape(username))}\n"
        f"{format_bullet('Канал', '«' + html.escape(channel_label(channel)) + '»')}\n"
        f"{format_bullet('Роль', role_label(ctx['role']))}\n"
        f"{format_bullet('Черновики', drafts)}\n\n"
        f"{format_hint('Подключение нового канала, выбор текущего, участники и уведомления.')}"
    )


def settings_text(ctx: dict) -> str:
    channel = ctx["channel"]
    style, persona, emotion = _prompt_titles(ctx)
    return (
        "⚙️ <b>Настройки канала</b>\n"
        f"{format_hint('«' + html.escape(channel_label(channel)) + '»')}\n\n"
        f"{format_bullet('Длина', post_length_label(ctx['settings']))}\n"
        f"{format_bullet('Стиль', style)}\n"
        f"{format_bullet('Персона', persona)}\n"
        f"{format_bullet('Эмоции', emotion)}\n"
        f"{format_bullet('Режим сна', sleep_label(ctx['settings']))}\n\n"
        f"{format_hint('Выберите настройку ниже.')}"
    )


def channel_text(ctx: dict) -> str:
    channel = ctx["channel"]
    settings = ctx["settings"]
    mode = settings.mode if settings is not None else "manual"
    drafts = f"{ctx['pending']} из {ctx['drafts_limit']}"
    return (
        "📝 <b>Канал</b>\n"
        f"{format_hint('«' + html.escape(channel_label(channel)) + '»')}\n\n"
        f"{format_bullet('Режим', mode_label(mode))}\n"
        f"{format_bullet('Черновики', drafts)}\n"
        f"{format_bullet('Режим сна', sleep_label(settings))}\n\n"
        f"{_next_run_block(ctx)}\n\n"
        f"{format_hint('Создайте пост вручную или откройте полный статус.')}"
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
    if channel is not None:
        rows.append([_button("🔄 Обновить", MENU_MAIN)])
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
    sleep_text = (
        "😴 Сон: вкл"
        if settings is not None and settings.sleep_enabled
        else "😴 Сон: выкл"
    )
    rows = [
        [
            _button("📏 Длина", MENU_SETTINGS_LENGTH),
            _button("🎨 Стиль", MENU_SETTINGS_STYLE),
        ],
        [
            _button("🗣 Персона", MENU_SETTINGS_PERSONA),
            _button("🎭 Эмоции", MENU_SETTINGS_EMOTIONS),
        ],
        [
            _button("📚 Расписание", MENU_SETTINGS_WIZARD),
            _button(sleep_text, MENU_SETTINGS_SLEEP),
        ],
        [_button("🚪 Отключить канал", MENU_SETTINGS_UNLINK)],
        _back_row(MENU_CABINET) + _exit_row(),
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def channel_keyboard(ctx: dict) -> InlineKeyboardMarkup:
    settings = ctx["settings"]
    sleep_text = (
        "😴 Режим сна: включён"
        if settings is not None and settings.sleep_enabled
        else "😴 Режим сна: выключен"
    )
    rows = [
        [_button("✍️ Создать пост", MENU_CHANNEL_NEW_POST)],
        [_button("📊 Статус канала", MENU_CHANNEL_STATUS)],
        [_button(sleep_text, MENU_CHANNEL_SLEEP)],
        [_button("🔄 Обновить", MENU_CHANNEL)],
        _back_row(MENU_MAIN),
        _exit_row(),
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def status_keyboard() -> InlineKeyboardMarkup:
    rows = [
        [_button("🔄 Обновить", MENU_CHANNEL_STATUS)],
        _back_row(MENU_CHANNEL),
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
    "MENU_CHANNEL_SLEEP",
    "TAGLINE",
    "POST_LENGTH_LABELS",
    "STYLE_LABELS",
    "DEFAULT_TIMEZONE",
    "channel_label",
    "format_bullet",
    "format_hint",
    "format_local_dt",
    "wizard_text",
    "load_menu_context",
    "main_menu_text",
    "cabinet_text",
    "settings_text",
    "channel_text",
    "post_length_label",
    "role_label",
    "mode_label",
    "status_label",
    "sleep_label",
    "main_menu_keyboard",
    "cabinet_keyboard",
    "settings_keyboard",
    "channel_keyboard",
    "status_keyboard",
]

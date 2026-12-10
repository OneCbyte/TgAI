import html
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.keyboards import (
    SCHEDULE_GENERATE,
    SCHEDULE_QUIET,
    menu_exit_button,
)
from db import repos


MENU_MAIN = "menu:main"
MENU_GENERATE_NOW = "menu:generate_now"
MENU_CLEAR_QUEUE = "menu:clear_queue"
MENU_CONTENT_STYLE = "menu:content_style"
MENU_MODE_SCHEDULE = "menu:mode_schedule"
MENU_CHANNELS_PEOPLE = "menu:channels_people"
MENU_MY_TOPICS = "menu:my_topics"
MENU_TOGGLE_PAUSE = "menu:toggle_pause"
MENU_CABINET = "menu:cabinet"
MENU_SETTINGS = "menu:settings"
MENU_CHANNEL = "menu:channel"

MENU_CABINET_CONNECT = "menu:cabinet:connect"
MENU_CABINET_LIST = "menu:cabinet:list"
MENU_CABINET_MEMBERS = "menu:cabinet:members"
MENU_CABINET_NOTIFICATIONS = "menu:cabinet:notifications"
MENU_CABINET_INVITE = "menu:cabinet:invite"

MENU_SETTINGS_PAGE_1 = "menu:settings:page1"
MENU_SETTINGS_PAGE_2 = "menu:settings:page2"
MENU_SETTINGS_TOPICS = "menu:settings:topics"
MENU_SETTINGS_SCHEDULE = "menu:settings:schedule"
MENU_SETTINGS_PUBLICATION = "menu:settings:publication"
MENU_SETTINGS_LINKS = "menu:settings:links"
MENU_SETTINGS_LENGTH = "menu:settings:length"
MENU_SETTINGS_STYLE = "menu:settings:style"
MENU_SETTINGS_PERSONA = "menu:settings:persona"
MENU_SETTINGS_EMOTIONS = "menu:settings:emotions"
MENU_SETTINGS_SLEEP = "menu:settings:sleep"
MENU_SETTINGS_PROMPT = "menu:settings:prompt"
# Kept for callback buttons in messages sent before the two-page settings.
MENU_SETTINGS_WIZARD = "menu:settings:wizard"

MENU_CHANNEL_NEW_POST = "menu:channel:new_post"
MENU_CHANNEL_STATUS = "menu:channel:status"
MENU_CHANNEL_SLEEP = "menu:channel:sleep"
MENU_CHANNEL_UNLINK = "menu:channel:unlink"

POST_LENGTH_LABELS = {
    "short": "короткий — до 400 символов",
    "medium": "средний — до 800 символов",
    "long": "длинный — до 1000 символов",
}
DEFAULT_TIMEZONE = "Europe/Moscow"


def _button(
    text: str,
    callback_data: str,
) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=callback_data)


def _two_columns(
    buttons: list[InlineKeyboardButton],
) -> list[list[InlineKeyboardButton]]:
    return [buttons[index:index + 2] for index in range(0, len(buttons), 2)]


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
        "⚙️ <b>Настройки канала</b>\n"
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


def short_length_label(settings) -> str:
    post_length = getattr(settings, "post_length", None) or "medium"
    return {
        "short": "короткая",
        "medium": "средняя",
        "long": "длинная",
        "custom": "своя",
    }.get(post_length, post_length)


def pause_label(settings) -> str:
    enabled = bool(getattr(settings, "sleep_enabled", 0))
    return "⏸ Пауза: вкл" if enabled else "▶️ Пауза: выкл"


def notifications_label(ctx: dict) -> str:
    enabled = bool(ctx.get("notifications_enabled"))
    return "🔔 Уведомления: вкл" if enabled else "🔕 Уведомления: выкл"


def links_button_label(settings) -> str:
    enabled = bool(getattr(settings, "show_source_links", 0))
    return "🔗 Ссылки: Вкл" if enabled else "🔗 Ссылки: Выкл"


def format_interval(seconds: int | None) -> str:
    seconds = int(seconds or 0)
    if seconds % 3600 == 0:
        return f"{seconds // 3600} ч"
    if seconds < 3600:
        if seconds % 60 == 0:
            return f"{seconds // 60} мин"
        return f"{seconds} сек"
    hours, remainder = divmod(seconds, 3600)
    minutes = remainder // 60
    return f"{hours} ч {minutes} мин"


def quiet_label(settings) -> str:
    enabled = bool(getattr(settings, "quiet_enabled", 0))
    quiet_from = getattr(settings, "quiet_from", None)
    quiet_to = getattr(settings, "quiet_to", None)
    if not enabled or quiet_from is None or quiet_to is None:
        return "выключены"
    return (
        f"{quiet_from.strftime('%H:%M')}–"
        f"{quiet_to.strftime('%H:%M')}"
    )


def links_label(settings) -> str:
    return "показывать" if getattr(settings, "show_source_links", 0) else "не показывать"


def topics_label(ctx: dict) -> str:
    topics = ctx.get("topics") or []
    if not topics:
        return "не выбраны"
    return ", ".join(html.escape(topic.name_ru) for topic in topics)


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


def _format_number(value: int) -> str:
    return f"{int(value):,}".replace(",", " ")


def metrics_block(
    metrics: dict,
    timezone_name: str | None = None,
    days: int = 7,
) -> str:
    topic_posts = metrics.get("topic_posts") or []
    if topic_posts:
        topics = ", ".join(
            f"{html.escape(str(item['name']))} — {item['count']}"
            for item in topic_posts[:3]
        )
    else:
        topics = "нет публикаций"

    approved = int(metrics.get("approved") or 0)
    rejected = int(metrics.get("rejected") or 0)
    events = int(metrics.get("events") or 0)
    unmatched = int(metrics.get("unmatched") or 0)
    avg_sources = float(metrics.get("avg_sources") or 0.0)
    share = float(metrics.get("multi_source_share") or 0.0)
    quality = f"событий {events}"
    if events:
        quality += (
            f" · {avg_sources:.1f} ист./событие"
            f" · ≥2 источников {round(share * 100)}%"
            f" · без темы {unmatched}"
        )
    else:
        quality += f" · без темы {unmatched}"

    tokens = int(metrics.get("llm_tokens") or 0)
    calls = int(metrics.get("llm_calls") or 0)
    usage = (
        f"{_format_number(tokens)} токенов · {calls} вызовов"
        if calls
        else "нет данных"
    )
    last_match = format_local_dt(
        metrics.get("last_match_at"),
        timezone_name,
        empty="—",
    )
    return (
        f"\n\n<blockquote>📈 <b>Метрики за {days} дней</b>\n"
        f"{format_bullet('Темы', topics)}\n"
        f"{format_bullet('Решения', f'✅ {approved} · ❌ {rejected}')}\n"
        f"{format_bullet('События', quality)}\n"
        f"{format_bullet('LLM', usage)}\n"
        f"{format_bullet('Последнее совпадение', last_match)}"
        "</blockquote>"
    )


def _prompt_titles(ctx: dict) -> tuple[str, str, str]:
    selection = ctx.get("prompt_selection") or {}

    style_block = selection.get("style")
    style = (
        html.escape(style_block.title)
        if style_block is not None
        else "не выбран"
    )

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
            "topics": [],
            "pending": 0,
            "drafts_limit": 0,
            "waiting": 0,
            "event_queue": 0,
            "channels_count": 0,
            "notifications_enabled": False,
            "notify_approvals": False,
            "notify_publications": False,
            "sleep_enabled": False,
            "job_status": None,
            "next_run_at": None,
            "timezone": timezone_name,
        }

    channel_timezone = channel.timezone or timezone_name

    membership = await repos.get_membership(session, client_id, channel.id)
    settings = await repos.get_channel_settings(session, channel.id)
    selection = await repos.get_channel_prompt_selection(
        session,
        channel.id,
        settings,
    )
    topics = await repos.get_channel_topics(session, channel.id)
    pending = await repos.count_pending_drafts(session, channel.id)
    diagnostics = await repos.get_channel_generation_diagnostics(
        session,
        channel.id,
    )
    event_queue = await repos.count_channel_event_queue(session, channel.id)
    channels_count = len(await repos.list_client_channels(session, client_id))
    job = diagnostics["job"]
    return {
        "client_id": client_id,
        "channel": channel,
        "role": membership.role if membership is not None else None,
        "settings": settings,
        "prompt_selection": selection,
        "topics": topics,
        "pending": pending,
        "drafts_limit": (
            settings.drafts_limit if settings is not None else 50
        ),
        "waiting": event_queue,
        "event_queue": event_queue,
        "channels_count": channels_count,
        "notifications_enabled": bool(
            membership is not None
            and (membership.notify_approvals or membership.notify_publications)
        ),
        "notify_approvals": bool(
            membership is not None and membership.notify_approvals
        ),
        "notify_publications": bool(
            membership is not None and membership.notify_publications
        ),
        "sleep_enabled": bool(
            settings is not None and settings.sleep_enabled
        ),
        "job_status": job.status if job is not None else None,
        "next_run_at": job.next_run_at if job is not None else None,
        "timezone": channel_timezone,
    }


def main_menu_text(ctx: dict, user) -> str:
    channel = ctx["channel"]
    if channel is None:
        return (
            "🎛 <b>Пульт управления</b>\n\n"
            f"{format_bullet('Канал', 'нет подключённого канала')}\n\n"
            "<blockquote>🚀 Подключите канал — настроим рубрики, "
            "источники и стиль.</blockquote>"
        )

    settings = ctx["settings"]
    mode = settings.mode if settings is not None else "manual"
    drafts = f"{ctx['pending']} из {ctx['drafts_limit']}"
    event_queue = ctx.get("event_queue", ctx.get("waiting", 0))
    paused = bool(ctx.get("sleep_enabled")) or ctx.get("job_status") == "paused"
    if paused:
        generation_status = "⏸ <b>Генерация на паузе</b>"
    else:
        next_run = format_local_dt(
            ctx["next_run_at"],
            ctx.get("timezone"),
            empty="не запланирована",
        )
        generation_status = (
            "🕒 <b>Следующая генерация</b>\n"
            f"{next_run}"
        )
    return (
        "🎛 <b>Пульт управления</b>\n\n"
        f"{format_bullet('Канал', '«' + html.escape(channel_label(channel)) + '» · ' + mode_label(mode))}\n"
        f"{format_bullet('Черновиков', drafts)}\n"
        f"{format_bullet('В очереди событий', str(event_queue))}\n\n"
        f"<blockquote>{generation_status}</blockquote>"
    )


def content_style_text(ctx: dict) -> str:
    channel = ctx["channel"]
    settings = ctx["settings"]
    topics = ctx.get("topics") or []
    style, persona, emotion = _prompt_titles(ctx)
    return (
        "🎨 <b>Контент и стиль</b>\n"
        f"{format_hint('«' + html.escape(channel_label(channel)) + '»')}\n\n"
        f"{format_bullet('Рубрики', f'{len(topics)} | {topics_label(ctx)}')}\n"
        f"{format_bullet('Длина', post_length_label(settings))}\n"
        f"{format_bullet('Структура', style)}\n"
        f"{format_bullet('Персона', persona)}\n"
        f"{format_bullet('Эмоции', emotion)}"
    )


def mode_schedule_text(ctx: dict) -> str:
    channel = ctx["channel"]
    settings = ctx["settings"]
    mode = getattr(settings, "mode", None) or "manual"
    batch_size = int(getattr(settings, "generate_batch_size", 5) or 5)
    effective_batch = 1 if mode == "auto" else batch_size
    if mode == "auto":
        mode_text = f"Авто · {effective_batch} черновик за цикл"
    else:
        mode_text = f"Ручной · {effective_batch} черновиков за цикл"
    return (
        "🕒 <b>Режим и график</b>\n"
        f"{format_hint('«' + html.escape(channel_label(channel)) + '»')}\n\n"
        f"{format_bullet('Режим публикации', mode_text)}\n"
        f"{format_bullet('Частота генерации', format_interval(getattr(settings, 'generate_interval_sec', 900)))}\n"
        f"{format_bullet('Тихие часы', quiet_label(settings))}\n\n"
        f"{format_hint('Сбор: задаётся оператором на источнике.')}"
    )


def channels_people_text(ctx: dict, user) -> str:
    channel = ctx["channel"]
    username = (
        f"@{getattr(user, 'username', None)}"
        if getattr(user, "username", None)
        else f"ID {getattr(user, 'id', '—')}"
    )
    if channel is None:
        return (
            "👥 <b>Каналы и люди</b>\n\n"
            f"{format_bullet('Аккаунт', html.escape(username))}\n"
            f"{format_bullet('Всего подключено каналов', '0')}\n\n"
            f"{format_hint('Подключите канал, чтобы управлять командой и публикациями.')}"
        )
    return (
        "👥 <b>Каналы и люди</b>\n"
        f"{format_hint('«' + html.escape(channel_label(channel)) + '»')}\n\n"
        f"{format_bullet('Аккаунт', html.escape(username))}\n"
        f"{format_bullet('Всего подключено каналов', str(ctx.get('channels_count', 0)))}\n"
        f"{format_bullet('Текущий канал', '«' + html.escape(channel_label(channel)) + '»')}\n"
        f"{format_bullet('Статус', role_label(ctx.get('role')))}"
    )


def detailed_status_text(
    ctx: dict,
    metrics: dict | None = None,
    last_grouping_at: datetime | None = None,
) -> str:
    channel = ctx["channel"]
    settings = ctx["settings"]
    mode = getattr(settings, "mode", None) or "manual"
    style, persona, emotion = _prompt_titles(ctx)
    event_queue = ctx.get("event_queue", ctx.get("waiting", 0))
    drafts = f"{ctx.get('pending', 0)} из {ctx.get('drafts_limit', 0)}"
    if ctx.get("sleep_enabled"):
        next_run_label = "на паузе"
    else:
        next_run_label = format_local_dt(
            ctx.get("next_run_at"),
            ctx.get("timezone"),
            empty="не запланирована",
        )
    last_grouping_label = format_local_dt(
        last_grouping_at,
        ctx.get("timezone"),
        empty="—",
    )
    approvals = "вкл" if ctx.get("notify_approvals") else "выкл"
    publications = "вкл" if ctx.get("notify_publications") else "выкл"
    text = (
        "📊 <b>Подробный статус</b>\n"
        f"{format_hint('«' + html.escape(channel_label(channel)) + '»')}\n\n"
        f"{format_bullet('Статус канала', status_label(channel.status))}\n\n"
        "<blockquote>"
        "🔁 <b>Пайплайн и очереди</b>\n"
        f"{format_bullet('В очереди событий', str(event_queue))}\n"
        f"{format_bullet('Черновики', drafts)}\n"
        f"{format_bullet('Следующая генерация', next_run_label)}\n"
        f"{format_bullet('Последняя группировка', last_grouping_label)}"
        "</blockquote>\n\n"
        "<b>Текущий конфиг</b>\n"
        f"{format_bullet('Режим', mode_label(mode))}\n"
        f"{format_bullet('Сон', sleep_label(settings))}\n"
        f"{format_bullet('Тихие часы', quiet_label(settings))}\n"
        f"{format_bullet('Интервал генерации', format_interval(getattr(settings, 'generate_interval_sec', 900)))}\n"
        f"{format_bullet('Структура', style)}\n"
        f"{format_bullet('Персона', persona)}\n"
        f"{format_bullet('Эмоции', emotion)}\n"
        f"{format_bullet('Длина', post_length_label(settings))}\n"
        f"{format_bullet('Ссылки', links_label(settings))}\n\n"
        "<b>Сводка</b>\n"
        f"{format_bullet('Всего опубликовано', str(channel.posts_count))}\n"
        f"{format_bullet('Уведомления', f'согласования {approvals} · публикации {publications}')}"
    )
    if metrics is not None:
        text += metrics_block(metrics, ctx.get("timezone"))
    return text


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


def settings_text(ctx: dict, page: int = 1) -> str:
    channel = ctx["channel"]
    settings = ctx["settings"]
    header = (
        "⚙️ <b>Настройки канала</b>\n"
        f"{format_hint('«' + html.escape(channel_label(channel)) + '»')}\n"
        f"{format_hint(f'Страница {page} из 2')}\n\n"
    )
    if page == 2:
        style, persona, emotion = _prompt_titles(ctx)
        return (
            header
            + f"{format_bullet('Длина', post_length_label(settings))}\n"
            f"{format_bullet('Структура', style)}\n"
            f"{format_bullet('Персона', persona)}\n"
            f"{format_bullet('Эмоции', emotion)}"
        )

    mode = getattr(settings, "mode", None) or "manual"
    batch_size = getattr(settings, "generate_batch_size", None) or 1
    return (
        header
        + f"{format_bullet('Рубрики', topics_label(ctx))}\n"
        f"{format_bullet('Генерация постов', format_interval(getattr(settings, 'generate_interval_sec', 900)))}\n"
        f"{format_bullet('Тихие часы', quiet_label(settings))}\n"
        f"{format_bullet('Ссылки', links_label(settings))}\n"
        f"{format_bullet('Режим', mode_label(mode))}\n"
        f"{format_bullet('Черновиков за цикл', str(batch_size))}\n"
        f"{format_bullet('Сон', sleep_label(settings))}"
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
    if channel is None:
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [_button("➕ Подключить канал", MENU_CABINET_CONNECT)],
                _exit_row(),
            ]
        )

    rows: list[list[InlineKeyboardButton]] = [
        [_button("⚡ Сгенерировать сейчас", MENU_GENERATE_NOW)],
        [
            _button("✍️ + Создать пост", MENU_CHANNEL_NEW_POST),
            _button(pause_label(ctx["settings"]), MENU_TOGGLE_PAUSE),
        ],
    ]
    if role == "owner":
        rows.append(
            [
                _button("🕒 Режим и график", MENU_MODE_SCHEDULE),
                _button(notifications_label(ctx), MENU_CABINET_NOTIFICATIONS),
            ]
        )
        rows.append(
            [
                _button("👥 Каналы и люди", MENU_CHANNELS_PEOPLE),
                _button("🎨 Контент и стиль", MENU_CONTENT_STYLE),
            ]
        )
    else:
        rows.append(
            [_button(notifications_label(ctx), MENU_CABINET_NOTIFICATIONS)]
        )
        rows.append([_button("👥 Каналы и люди", MENU_CHANNELS_PEOPLE)])
    rows.append([_button("🗂 Мои темы", MENU_MY_TOPICS)])
    rows.append([_button("📊 Подробный статус", MENU_CHANNEL_STATUS)])
    rows.append(_exit_row())
    return InlineKeyboardMarkup(inline_keyboard=rows)


def content_style_keyboard(ctx: dict) -> InlineKeyboardMarkup:
    settings = ctx["settings"]
    topics_count = len(ctx.get("topics") or [])
    rows = [
        [
            _button(f"📚 Рубрики ({topics_count})", MENU_SETTINGS_TOPICS),
            _button(
                f"📏 Длина: {short_length_label(settings)}",
                MENU_SETTINGS_LENGTH,
            ),
        ],
        [
            _button("🎨 Структура", MENU_SETTINGS_STYLE),
            _button("🗣 Персона", MENU_SETTINGS_PERSONA),
        ],
        [
            _button("🎭 Эмоции", MENU_SETTINGS_EMOTIONS),
            _button(links_button_label(settings), MENU_SETTINGS_LINKS),
        ],
        [_button("🧩 Итоговый промпт", MENU_SETTINGS_PROMPT)],
        [_button("← В главное меню", MENU_MAIN)],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def mode_schedule_keyboard(ctx: dict) -> InlineKeyboardMarkup:
    settings = ctx["settings"]
    mode = getattr(settings, "mode", None) or "manual"
    rows = [
        [
            _button(f"Режим: {mode_label(mode)}", MENU_SETTINGS_PUBLICATION),
            _button("☀️ Тихие часы", SCHEDULE_QUIET),
        ],
        [_button("🕒 Частота генерации", SCHEDULE_GENERATE)],
        [_button("← В главное меню", MENU_MAIN)],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def channels_people_keyboard(ctx: dict) -> InlineKeyboardMarkup:
    role = ctx.get("role")
    unlink_text = (
        "🚪 Покинуть канал" if role == "admin" else "🚪 Удалить канал"
    )
    rows = [
        [
            _button("📋 Мои каналы", MENU_CABINET_LIST),
            _button("👥 Администраторы", MENU_CABINET_MEMBERS),
        ],
        [
            _button("➕ Подключить канал", MENU_CABINET_CONNECT),
            _button(unlink_text, MENU_CHANNEL_UNLINK),
        ],
        [_button("← В главное меню", MENU_MAIN)],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def status_keyboard() -> InlineKeyboardMarkup:
    rows = [
        [_button("🔄 Обновить данные", MENU_CHANNEL_STATUS)],
        [_button("🧹 Очистить очередь событий", MENU_CLEAR_QUEUE)],
        [_button("← В главное меню", MENU_MAIN)],
    ]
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
    rows.append(_back_row(MENU_MAIN))
    return InlineKeyboardMarkup(inline_keyboard=rows)


def settings_keyboard(ctx: dict, page: int = 1) -> InlineKeyboardMarkup:
    settings = ctx["settings"]
    sleep_text = (
        "😴 Сон: вкл"
        if settings is not None and settings.sleep_enabled
        else "😴 Сон: выкл"
    )
    if page == 2:
        rows = [
            [
                _button("📏 Длина", MENU_SETTINGS_LENGTH),
                _button("🎨 Структура", MENU_SETTINGS_STYLE),
            ],
            [
                _button("🗣 Персона", MENU_SETTINGS_PERSONA),
                _button("🎭 Эмоции", MENU_SETTINGS_EMOTIONS),
            ],
            [_button("🧩 Системный промпт", MENU_SETTINGS_PROMPT)],
            [
                _button("← Назад", MENU_SETTINGS_PAGE_1),
                _button("← В кабинет", MENU_CABINET),
            ],
        ]
        return InlineKeyboardMarkup(inline_keyboard=rows)

    rows = [
        [
            _button("📚 Рубрики", MENU_SETTINGS_TOPICS),
            _button("🕒 Расписание", MENU_SETTINGS_SCHEDULE),
        ],
        [
            _button("🔗 Ссылки", MENU_SETTINGS_LINKS),
            _button(sleep_text, MENU_SETTINGS_SLEEP),
        ],
        [_button("📣 Режим публикации", MENU_SETTINGS_PUBLICATION)],
        [
            _button("← Назад", MENU_CABINET),
            _button("➡️ Ещё", MENU_SETTINGS_PAGE_2),
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def channel_keyboard(ctx: dict) -> InlineKeyboardMarkup:
    settings = ctx["settings"]
    role = ctx["role"]
    sleep_text = (
        "😴 Сон: вкл"
        if settings is not None and settings.sleep_enabled
        else "😴 Сон: выкл"
    )
    unlink_text = (
        "🚪 Покинуть канал"
        if role == "admin"
        else "🚪 Отключить канал"
    )
    rows = [
        [_button("✍️ Создать пост", MENU_CHANNEL_NEW_POST)],
        [_button("📊 Статус канала", MENU_CHANNEL_STATUS)],
        [_button(sleep_text, MENU_CHANNEL_SLEEP)],
        [_button(unlink_text, MENU_CHANNEL_UNLINK)],
        [_button("🔄 Обновить", MENU_CHANNEL)],
        _back_row(MENU_MAIN),
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


__all__ = [
    "MENU_MAIN",
    "MENU_GENERATE_NOW",
    "MENU_CLEAR_QUEUE",
    "MENU_CONTENT_STYLE",
    "MENU_MODE_SCHEDULE",
    "MENU_CHANNELS_PEOPLE",
    "MENU_MY_TOPICS",
    "MENU_TOGGLE_PAUSE",
    "MENU_CABINET",
    "MENU_SETTINGS",
    "MENU_CHANNEL",
    "MENU_CABINET_CONNECT",
    "MENU_CABINET_LIST",
    "MENU_CABINET_MEMBERS",
    "MENU_CABINET_NOTIFICATIONS",
    "MENU_CABINET_INVITE",
    "MENU_SETTINGS_WIZARD",
    "MENU_SETTINGS_PAGE_1",
    "MENU_SETTINGS_PAGE_2",
    "MENU_SETTINGS_TOPICS",
    "MENU_SETTINGS_SCHEDULE",
    "MENU_SETTINGS_PUBLICATION",
    "MENU_SETTINGS_LINKS",
    "MENU_SETTINGS_LENGTH",
    "MENU_SETTINGS_STYLE",
    "MENU_SETTINGS_PERSONA",
    "MENU_SETTINGS_EMOTIONS",
    "MENU_SETTINGS_SLEEP",
    "MENU_SETTINGS_PROMPT",
    "MENU_CHANNEL_NEW_POST",
    "MENU_CHANNEL_STATUS",
    "MENU_CHANNEL_SLEEP",
    "MENU_CHANNEL_UNLINK",
    "POST_LENGTH_LABELS",
    "DEFAULT_TIMEZONE",
    "channel_label",
    "format_bullet",
    "format_hint",
    "format_local_dt",
    "wizard_text",
    "load_menu_context",
    "main_menu_text",
    "content_style_text",
    "mode_schedule_text",
    "channels_people_text",
    "detailed_status_text",
    "cabinet_text",
    "settings_text",
    "channel_text",
    "post_length_label",
    "short_length_label",
    "pause_label",
    "notifications_label",
    "links_button_label",
    "format_interval",
    "quiet_label",
    "links_label",
    "topics_label",
    "role_label",
    "mode_label",
    "status_label",
    "sleep_label",
    "main_menu_keyboard",
    "content_style_keyboard",
    "mode_schedule_keyboard",
    "channels_people_keyboard",
    "cabinet_keyboard",
    "settings_keyboard",
    "channel_keyboard",
    "status_keyboard",
]

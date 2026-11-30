from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def topics_keyboard(
    selected_codes: set[str],
    topics: list,
) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text=("✅ " if topic.code in selected_codes else " ") + topic.name_ru,
                callback_data="topic:" + topic.code,
            )
        ]
        for topic in topics
    ]
    rows.append(
        [InlineKeyboardButton(text="Готово ➡️", callback_data="topics:done")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _interval_keyboard(
    prefix: str,
    current: int,
    options: tuple[tuple[str, int], ...],
) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text=("✅ " if seconds == current else " ") + label,
                callback_data=f"{prefix}:{seconds}",
            )
        ]
        for label, seconds in options
    ]
    rows.append(
        [
            InlineKeyboardButton(
                text="Далее ➡️",
                callback_data=f"{prefix}:done",
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def collect_interval_keyboard(current: int) -> InlineKeyboardMarkup:
    return _interval_keyboard(
        "cint",
        current,
        (
            ("30 сек", 30),
            ("1 мин", 60),
            ("5 мин", 300),
            ("15 мин", 900),
            ("30 мин", 1800),
            ("60 мин", 3600),
        ),
    )


def generate_interval_keyboard(current: int) -> InlineKeyboardMarkup:
    return _interval_keyboard(
        "gint",
        current,
        (
            ("2 мин", 120),
            ("5 мин", 300),
            ("15 мин", 900),
            ("30 мин", 1800),
            ("60 мин", 3600),
            ("2 часа", 7200),
            ("6 часов", 21600),
        ),
    )


def generate_batch_keyboard(current: int) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text=("✅ " if value == current else " ") + str(value),
                callback_data=f"gbatch:{value}",
            )
        ]
        for value in range(1, 6)
    ]
    rows.append(
        [InlineKeyboardButton(text="Далее ➡️", callback_data="gbatch:done")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def mode_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🖐 Ручной — проверять черновики",
                    callback_data="mode:manual",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🤖 Авто — публиковать сразу",
                    callback_data="mode:auto",
                )
            ],
        ]
    )


def quiet_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔔 Не нужны",
                    callback_data="quiet:off",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🌙 23:00–08:00",
                    callback_data="quiet:2308",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🌙 00:00–07:00",
                    callback_data="quiet:0007",
                )
            ],
        ]
    )


def source_links_keyboard(show_source_links: int) -> InlineKeyboardMarkup:
    toggle_text = (
        "❌ Не показывать"
        if show_source_links
        else "✅ Показывать"
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=toggle_text,
                    callback_data="slinks:toggle",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Готово ➡️",
                    callback_data="slinks:done",
                )
            ],
        ]
    )


def active_channel_keyboard(channels: list, active_channel_id: int) -> InlineKeyboardMarkup:
    rows = []
    for channel in channels:
        title = channel.title or channel.username or f"Канал {channel.id}"
        username = f" ({channel.username})" if channel.username else ""
        marker = "✅ " if channel.id == active_channel_id else ""
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{marker}{title}{username}"[:64],
                    callback_data=f"channel:activate:{channel.id}",
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def notification_settings_keyboard(
    notify_approvals: int,
    notify_publications: int,
    channel_id: int,
) -> InlineKeyboardMarkup:
    approval_state = "вкл" if notify_approvals else "выкл"
    publication_state = "вкл" if notify_publications else "выкл"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"{('✅' if notify_approvals else '🔕')} Согласования: {approval_state}",
                    callback_data=f"notify:toggle:{channel_id}:approvals",
                )
            ],
            [
                InlineKeyboardButton(
                    text=f"{('✅' if notify_publications else '🔕')} Публикации: {publication_state}",
                    callback_data=f"notify:toggle:{channel_id}:publications",
                )
            ],
        ]
    )


def new_post_composition_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✅ Готово", callback_data="newpost:done")],
            [InlineKeyboardButton(text="Отмена", callback_data="newpost:cancel")],
        ]
    )


def recheck_keyboard(channel_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔄 Перепроверить",
                    callback_data=f"recheck:{channel_id}",
                )
            ]
        ]
    )


def _choice_rows(prefix: str, current: str, options: list[tuple[str, str]]):
    return [
        [
            InlineKeyboardButton(
                text=("✅ " if current == value else "") + label,
                callback_data=f"{prefix}:set:{value}",
            )
        ]
        for label, value in options
    ]


def length_keyboard(current: str, has_custom: bool) -> InlineKeyboardMarkup:
    rows = _choice_rows(
        "length",
        current,
        [
            ("Короткий (<400)", "short"),
            ("Средний (<800)", "medium"),
            ("Длинный (<1600)", "long"),
            ("Свой размер…", "custom"),
        ],
    )
    if has_custom:
        rows.append(
            [
                InlineKeyboardButton(
                    text="🗑 Удалить свой размер",
                    callback_data="length:delete_custom",
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def prompt_blocks_keyboard(
    kind: str,
    blocks: list,
    selected_block,
) -> InlineKeyboardMarkup:
    selected_id = selected_block.id if selected_block is not None else None
    rows = [
        [
            InlineKeyboardButton(
                text=("✅ " if block.id == selected_id else " ") + block.title,
                callback_data=f"pblock:{kind}:{block.id}",
            )
        ]
        for block in blocks
    ]
    rows.append(
        [
            InlineKeyboardButton(
                text="➕ Создать свой",
                callback_data=f"pblock:{kind}:new",
            )
        ]
    )
    if selected_block is not None and not selected_block.is_system:
        rows.append(
            [
                InlineKeyboardButton(
                    text="🗑 Удалить свой",
                    callback_data=f"pblock:{kind}:delete",
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text="👁 Показать system prompt",
                callback_data=f"pblock:{kind}:preview",
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)

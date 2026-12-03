from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


EXIT_CALLBACK = "menu:exit"

INTERVAL_PRESETS = (
    ("2 мин", 120),
    ("5 мин", 300),
    ("15 мин", 900),
    ("30 мин", 1800),
)
INTERVAL_PRESET_SECONDS = tuple(seconds for _, seconds in INTERVAL_PRESETS)

WIZARD_BACK_TOPICS = "wizard:back:topics"
WIZARD_BACK_COLLECT = "wizard:back:collect"
WIZARD_BACK_GENERATE = "wizard:back:generate"
WIZARD_BACK_BATCH = "wizard:back:batch"
WIZARD_BACK_MODE = "wizard:back:mode"
WIZARD_BACK_QUIET = "wizard:back:quiet"

SCHEDULE_QUIET = "schedule:quiet"
SCHEDULE_COLLECT = "schedule:collect"
SCHEDULE_GENERATE = "schedule:generate"
SCHEDULE_BACK = "schedule:back"

PUBLICATION_MODE_PREFIX = "pub:mode:"
PUBLICATION_BATCH = "pub:batch"
PUBLICATION_BATCH_PREFIX = "pub:batch:"
PUBLICATION_BACK = "pub:back"

SOURCE_LINKS_SET_PREFIX = "slinks:set:"


def menu_exit_button() -> InlineKeyboardButton:
    return InlineKeyboardButton(text="✖️ Выход", callback_data=EXIT_CALLBACK)


def _grid(
    buttons: list[InlineKeyboardButton],
    columns: int,
) -> list[list[InlineKeyboardButton]]:
    return [
        buttons[index:index + columns]
        for index in range(0, len(buttons), columns)
    ]


def _with_back(
    rows,
    *,
    back_callback: str | None = None,
) -> InlineKeyboardMarkup:
    if back_callback is not None:
        rows.append(
            [
                InlineKeyboardButton(
                    text="← Назад",
                    callback_data=back_callback,
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def menu_back_keyboard(
    callback_data: str,
    label: str = "← Назад",
) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=label, callback_data=callback_data)]
        ]
    )


def topics_keyboard(
    selected_codes: set[str],
    topics: list,
    back_callback: str | None = None,
) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(
            text=("✅ " if topic.code in selected_codes else " ") + topic.name_ru,
            callback_data="topic:" + topic.code,
        )
        for topic in topics
    ]
    all_buttons = [
        button
        for button, topic in zip(buttons, topics)
        if topic.code == "all"
    ]
    other_buttons = [
        button
        for button, topic in zip(buttons, topics)
        if topic.code != "all"
    ]
    rows = [[button] for button in all_buttons]
    rows.extend(_grid(other_buttons, 2))
    rows.append(
        [InlineKeyboardButton(text="Готово ➡️", callback_data="topics:done")]
    )
    return _with_back(rows, back_callback=back_callback)


def _interval_keyboard(
    prefix: str,
    current: int,
    options: tuple[tuple[str, int], ...] = INTERVAL_PRESETS,
    *,
    allow_custom: bool = True,
    back_callback: str | None = None,
) -> InlineKeyboardMarkup:
    preset_seconds = {seconds for _, seconds in options}
    buttons = [
        InlineKeyboardButton(
            text=("✅ " if seconds == current else " ") + label,
            callback_data=f"{prefix}:{seconds}",
        )
        for label, seconds in options
    ]
    rows = _grid(buttons, 2)
    if allow_custom:
        rows.append(
            [
                InlineKeyboardButton(
                    text=(
                        "✅ Свой…"
                        if current not in preset_seconds
                        else "Свой…"
                    ),
                    callback_data=f"{prefix}:custom",
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text="Далее ➡️",
                callback_data=f"{prefix}:done",
            )
        ]
    )
    return _with_back(rows, back_callback=back_callback)


def collect_interval_keyboard(
    current: int,
    back_callback: str | None = None,
) -> InlineKeyboardMarkup:
    return _interval_keyboard(
        "cint",
        current,
        back_callback=back_callback,
    )


def generate_interval_keyboard(
    current: int,
    back_callback: str | None = None,
) -> InlineKeyboardMarkup:
    return _interval_keyboard(
        "gint",
        current,
        back_callback=back_callback,
    )


def generate_batch_keyboard(
    current: int,
    back_callback: str | None = None,
) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(
            text=("✅ " if value == current else " ") + str(value),
            callback_data=f"gbatch:{value}",
        )
        for value in range(1, 6)
    ]
    rows = _grid(buttons, 3)
    rows.append(
        [InlineKeyboardButton(text="Далее ➡️", callback_data="gbatch:done")]
    )
    return _with_back(rows, back_callback=back_callback)


def mode_keyboard(back_callback: str | None = None) -> InlineKeyboardMarkup:
    rows = [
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
    return _with_back(rows, back_callback=back_callback)


def schedule_keyboard(
    back_callback: str | None = "menu:settings",
) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text="☀️ Тихие часы",
                callback_data=SCHEDULE_QUIET,
            )
        ],
        [
            InlineKeyboardButton(
                text="🕒 Сбор по рубрике",
                callback_data=SCHEDULE_COLLECT,
            ),
            InlineKeyboardButton(
                text="✍️ Генерация постов",
                callback_data=SCHEDULE_GENERATE,
            ),
        ],
    ]
    return _with_back(rows, back_callback=back_callback)


def quiet_keyboard(
    current: str | None = None,
    back_callback: str | None = None,
) -> InlineKeyboardMarkup:
    def label(text: str, value: str) -> str:
        if current is None:
            return text
        return ("✅ " if current == value else " ") + text

    rows = [
        [
            InlineKeyboardButton(
                text=label("🔔 Не нужны", "off"),
                callback_data="quiet:off",
            )
        ],
        [
            InlineKeyboardButton(
                text=label("🌙 23:00–08:00", "2308"),
                callback_data="quiet:2308",
            ),
            InlineKeyboardButton(
                text=label("🌙 00:00–07:00", "0007"),
                callback_data="quiet:0007",
            ),
        ],
        [
            InlineKeyboardButton(
                text=label("🌙 Свой…", "custom"),
                callback_data="quiet:custom",
            )
        ],
        [
            InlineKeyboardButton(
                text="Готово ➡️",
                callback_data="quiet:done",
            )
        ],
    ]
    return _with_back(rows, back_callback=back_callback)


def source_links_keyboard(
    show_source_links: int,
    back_callback: str | None = None,
) -> InlineKeyboardMarkup:
    def label(text: str, value: int) -> str:
        return ("✅ " if bool(show_source_links) == bool(value) else "") + text

    rows = [
        [
            InlineKeyboardButton(
                text=label("Показывать", 1),
                callback_data=f"{SOURCE_LINKS_SET_PREFIX}1",
            ),
            InlineKeyboardButton(
                text=label("Не показывать", 0),
                callback_data=f"{SOURCE_LINKS_SET_PREFIX}0",
            ),
        ]
    ]
    return _with_back(rows, back_callback=back_callback)


def publication_keyboard(
    current_mode: str,
    back_callback: str | None = "menu:settings",
) -> InlineKeyboardMarkup:
    def label(text: str, value: str) -> str:
        return ("✅ " if current_mode == value else "") + text

    rows = [
        [
            InlineKeyboardButton(
                text=label("📝 Ручной", "manual"),
                callback_data=f"{PUBLICATION_MODE_PREFIX}manual",
            ),
            InlineKeyboardButton(
                text=label("⚡ Авто", "auto"),
                callback_data=f"{PUBLICATION_MODE_PREFIX}auto",
            ),
        ],
        [
            InlineKeyboardButton(
                text="📦 Сколько черновиков за цикл",
                callback_data=PUBLICATION_BATCH,
            )
        ],
    ]
    return _with_back(rows, back_callback=back_callback)


def publication_batch_keyboard(
    current: int,
    back_callback: str | None = PUBLICATION_BACK,
) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(
            text=("✅ " if value == current else " ") + str(value),
            callback_data=f"{PUBLICATION_BATCH_PREFIX}{value}",
        )
        for value in range(1, 6)
    ]
    rows = _grid(buttons, 3)
    return _with_back(rows, back_callback=back_callback)


def active_channel_keyboard(
    channels: list,
    active_channel_id: int,
    back_callback: str | None = "menu:cabinet",
) -> InlineKeyboardMarkup:
    rows = []
    for channel in channels:
        title = channel.title or channel.username or f"Канал {channel.id}"
        username = f" ({channel.username})" if channel.username else ""
        marker = "✅ " if channel.id == active_channel_id else ""
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{marker}{title}{username}"[:64],
                    callback_data=f"channel:view:{channel.id}",
                )
            ]
        )
    return _with_back(rows, back_callback=back_callback)


def channel_card_keyboard(
    channel_id: int,
    role: str,
    back_callback: str | None = "menu:cabinet:list",
) -> InlineKeyboardMarkup:
    unlink_text = (
        "🚪 Покинуть канал"
        if role == "admin"
        else "🚪 Отключить канал"
    )
    rows = [
        [
            InlineKeyboardButton(
                text=unlink_text,
                callback_data=f"channel:unlink:{channel_id}",
            )
        ]
    ]
    return _with_back(rows, back_callback=back_callback)


def notification_settings_keyboard(
    notify_approvals: int,
    notify_publications: int,
    channel_id: int,
    back_callback: str | None = "menu:cabinet",
) -> InlineKeyboardMarkup:
    approval_state = "вкл" if notify_approvals else "выкл"
    publication_state = "вкл" if notify_publications else "выкл"
    rows = [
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
    return _with_back(rows, back_callback=back_callback)


def new_post_composition_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✅ Готово", callback_data="newpost:done")],
            [
                InlineKeyboardButton(
                    text="← Назад",
                    callback_data="menu:channel",
                ),
                InlineKeyboardButton(
                    text="Отмена",
                    callback_data="newpost:cancel",
                ),
            ],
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


def retry_publication_keyboard(draft_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔁 Повторить публикацию",
                    callback_data=f"draft:retry:{draft_id}",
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


def length_keyboard(
    current: str,
    has_custom: bool,
    back_callback: str | None = "menu:settings:page2",
) -> InlineKeyboardMarkup:
    rows = _choice_rows(
        "length",
        current,
        [
            ("Короткий (<400)", "short"),
            ("Средний (<800)", "medium"),
            ("Длинный (до 1000)", "long"),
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
    return _with_back(rows, back_callback=back_callback)


def prompt_blocks_keyboard(
    kind: str,
    blocks: list,
    selected_block,
    back_callback: str | None = "menu:settings:page2",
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
                text="👁 Показать свои промпты",
                callback_data=f"pblock:{kind}:preview",
            )
        ]
    )
    return _with_back(rows, back_callback=back_callback)

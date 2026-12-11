from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


TOPICS_LIST = "topics:list"
TOPIC_CREATE = "topics:create"
TOPIC_CREATE_TEMPLATE = "topics:create:template"
TOPIC_CREATE_OWN = "topics:create:own"
TOPIC_TEMPLATE_ADD_PREFIX = "topics:template:add:"
TOPIC_TEMPLATE_ADDED = "topics:template:added"
TOPIC_OPEN_PREFIX = "topics:open:"
TOPIC_EDIT_PREFIX = "topics:edit:"
TOPIC_PAUSE_PREFIX = "topics:pause:"
TOPIC_DELETE_PREFIX = "topics:delete:"
TOPIC_DELETE_CONFIRM_PREFIX = "topics:delete_confirm:"
TOPIC_DELETE_CANCEL_PREFIX = "topics:delete_cancel:"
TOPIC_CARD_PREVIEW_PREFIX = "topics:card_preview:"

TOPIC_SCOPE_ALL = "topics:scope:all"
TOPIC_SCOPE_BROAD = "topics:scope:broad"
TOPIC_BROAD_PREFIX = "topics:broad:"
TOPIC_BROAD_DONE = "topics:broad_done"
TOPIC_BROAD_BACK = "topics:broad_back"

TOPIC_KEYS_EDIT = "topics:keys:edit"
TOPIC_KEYS_CONTINUE = "topics:keys:continue"
TOPIC_KEYS_BACK = "topics:keys:back"
TOPIC_KEYS_SHOW = "topics:keys:show"

TOPIC_STRICT_PREFIX = "topics:strict:"
TOPIC_STRICT_BACK = "topics:strict_back"

TOPIC_PREVIEW_BAD = "topics:preview:bad"
TOPIC_PREVIEW_RETRY = "topics:preview:retry"
TOPIC_PREVIEW_SAVE = "topics:preview:save"
TOPIC_PREVIEW_BACK = "topics:preview:back"
TOPIC_FEEDBACK_BACK = "topics:feedback:back"

TOPIC_CANCEL = "topics:cancel"


def _button(text: str, callback_data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=callback_data)


def _close(*rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=list(rows))


def topics_list_keyboard(
    items: list[tuple[str, str]],
    can_create: bool,
) -> InlineKeyboardMarkup:
    rows = [[_button(text, callback)] for text, callback in items]
    if can_create:
        rows.append([_button("➕ Создать тему", TOPIC_CREATE)])
    rows.append([_button("← В главное меню", "menu:main")])
    return _close(*rows)


def topic_create_choice_keyboard(
    *,
    can_template: bool,
    can_own: bool,
) -> InlineKeyboardMarkup:
    rows = []
    if can_template:
        rows.append([_button("🧩 Из шаблона", TOPIC_CREATE_TEMPLATE)])
    if can_own:
        rows.append([_button("✍️ Своя с нуля", TOPIC_CREATE_OWN)])
    rows.append([_button("← В мои темы", TOPICS_LIST)])
    return _close(*rows)


def topic_templates_keyboard(
    templates: list,
    added_codes: set[str],
) -> InlineKeyboardMarkup:
    rows = []
    for template in templates:
        if template.code in added_codes:
            rows.append(
                [
                    _button(
                        f"✅ {template.title} · добавлена",
                        TOPIC_TEMPLATE_ADDED,
                    )
                ]
            )
        else:
            rows.append(
                [
                    _button(
                        f"➕ {template.title}",
                        f"{TOPIC_TEMPLATE_ADD_PREFIX}{template.code}",
                    )
                ]
            )
    rows.append([_button("← Назад", TOPIC_CREATE)])
    return _close(*rows)


def cancel_keyboard() -> InlineKeyboardMarkup:
    return _close(
        [_button("← В мои темы", TOPIC_CANCEL)],
    )


def topic_card_keyboard(topic) -> InlineKeyboardMarkup:
    if topic.status == "paused":
        toggle_text = "▶️ Возобновить"
    elif topic.status == "draft":
        toggle_text = "▶️ Активировать"
    else:
        toggle_text = "⏸ Пауза"
    return _close(
        [
            _button(toggle_text, f"{TOPIC_PAUSE_PREFIX}{topic.id}"),
            _button("✏️ Редактировать", f"{TOPIC_EDIT_PREFIX}{topic.id}"),
        ],
        [
            _button(
                "👀 Превью",
                f"{TOPIC_CARD_PREVIEW_PREFIX}{topic.id}",
            ),
            _button("🗑 Удалить", f"{TOPIC_DELETE_PREFIX}{topic.id}"),
        ],
        [_button("← В мои темы", TOPICS_LIST)],
    )


def delete_confirm_keyboard(topic_id: int) -> InlineKeyboardMarkup:
    return _close(
        [
            _button(
                "🗑 Удалить тему",
                f"{TOPIC_DELETE_CONFIRM_PREFIX}{topic_id}",
            ),
            _button(
                "← Оставить",
                f"{TOPIC_DELETE_CANCEL_PREFIX}{topic_id}",
            ),
        ],
    )


def scope_keyboard() -> InlineKeyboardMarkup:
    return _close(
        [_button("🌐 Все источники (ALL)", TOPIC_SCOPE_ALL)],
        [_button("📚 Только рубрики (broad)", TOPIC_SCOPE_BROAD)],
        [_button("← В мои темы", TOPIC_CANCEL)],
    )


def broad_topics_keyboard(
    topics: list,
    selected_ids: set[int],
) -> InlineKeyboardMarkup:
    buttons = [
        _button(
            ("✅ " if topic.id in selected_ids else " ") + topic.name_ru,
            f"{TOPIC_BROAD_PREFIX}{topic.id}",
        )
        for topic in topics
    ]
    rows = [
        buttons[index:index + 2]
        for index in range(0, len(buttons), 2)
    ]
    rows.append([_button("✅ Готово", TOPIC_BROAD_DONE)])
    rows.append([_button("← К области", TOPIC_BROAD_BACK)])
    return _close(*rows)


def keywords_keyboard() -> InlineKeyboardMarkup:
    return _close(
        [
            _button("✏️ Изменить ключи", TOPIC_KEYS_EDIT),
            _button("➡️ Продолжить", TOPIC_KEYS_CONTINUE),
        ],
        [_button("← К области", TOPIC_KEYS_BACK)],
    )


def keywords_edit_keyboard() -> InlineKeyboardMarkup:
    return _close(
        [_button("← К ключам", TOPIC_KEYS_SHOW)],
    )


def strictness_keyboard(current: str) -> InlineKeyboardMarkup:
    labels = (
        ("wider", "Шире"),
        ("norm", "Норм"),
        ("narrower", "Уже"),
    )
    rows = [
        [
            _button(
                ("✅ " if value == current else "") + label,
                f"{TOPIC_STRICT_PREFIX}{value}",
            )
            for value, label in labels
        ],
        [_button("← К ключам", TOPIC_STRICT_BACK)],
    ]
    return _close(*rows)


def preview_keyboard(mode: str) -> InlineKeyboardMarkup:
    rows = [
        [
            _button("🚩 Отметить неверные", TOPIC_PREVIEW_BAD),
            _button("🔄 Повторить", TOPIC_PREVIEW_RETRY),
        ],
    ]
    if mode in ("create", "edit"):
        rows.append([_button("✅ Сохранить тему", TOPIC_PREVIEW_SAVE)])
    back_text = (
        "← В карточку темы" if mode == "card" else "← К строгости"
    )
    rows.append([_button(back_text, TOPIC_PREVIEW_BACK)])
    return _close(*rows)


def feedback_keyboard() -> InlineKeyboardMarkup:
    return _close(
        [_button("← К превью", TOPIC_FEEDBACK_BACK)],
    )


def preview_error_keyboard(mode: str) -> InlineKeyboardMarkup:
    back_text = (
        "← В карточку темы" if mode == "card" else "← К строгости"
    )
    return _close(
        [
            _button("🔄 Повторить", TOPIC_PREVIEW_RETRY),
            _button(back_text, TOPIC_PREVIEW_BACK),
        ],
    )


__all__ = [
    "TOPICS_LIST",
    "TOPIC_CREATE",
    "TOPIC_CREATE_TEMPLATE",
    "TOPIC_CREATE_OWN",
    "TOPIC_TEMPLATE_ADD_PREFIX",
    "TOPIC_TEMPLATE_ADDED",
    "TOPIC_OPEN_PREFIX",
    "TOPIC_EDIT_PREFIX",
    "TOPIC_PAUSE_PREFIX",
    "TOPIC_DELETE_PREFIX",
    "TOPIC_DELETE_CONFIRM_PREFIX",
    "TOPIC_DELETE_CANCEL_PREFIX",
    "TOPIC_CARD_PREVIEW_PREFIX",
    "TOPIC_SCOPE_ALL",
    "TOPIC_SCOPE_BROAD",
    "TOPIC_BROAD_PREFIX",
    "TOPIC_BROAD_DONE",
    "TOPIC_BROAD_BACK",
    "TOPIC_KEYS_EDIT",
    "TOPIC_KEYS_CONTINUE",
    "TOPIC_KEYS_BACK",
    "TOPIC_KEYS_SHOW",
    "TOPIC_STRICT_PREFIX",
    "TOPIC_STRICT_BACK",
    "TOPIC_PREVIEW_BAD",
    "TOPIC_PREVIEW_RETRY",
    "TOPIC_PREVIEW_SAVE",
    "TOPIC_PREVIEW_BACK",
    "TOPIC_FEEDBACK_BACK",
    "TOPIC_CANCEL",
    "topics_list_keyboard",
    "topic_create_choice_keyboard",
    "topic_templates_keyboard",
    "cancel_keyboard",
    "topic_card_keyboard",
    "delete_confirm_keyboard",
    "scope_keyboard",
    "broad_topics_keyboard",
    "keywords_keyboard",
    "keywords_edit_keyboard",
    "strictness_keyboard",
    "preview_keyboard",
    "feedback_keyboard",
    "preview_error_keyboard",
]

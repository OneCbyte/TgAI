from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


SOURCES_LIST = "sources:list"
SOURCE_ADD = "sources:add"
SOURCE_ADD_CONFIRM = "sources:add:confirm"
SOURCE_ADD_CANCEL = "sources:add:cancel"
SOURCE_DELETE_PREFIX = "sources:delete:"
SOURCE_DELETE_CONFIRM_PREFIX = "sources:delete:confirm:"
SOURCE_DELETE_CANCEL_PREFIX = "sources:delete:cancel:"


def _button(text: str, callback_data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=callback_data)


def sources_list_keyboard(
    items: list[tuple[str, str]],
    *,
    can_add: bool,
) -> InlineKeyboardMarkup:
    rows = [[_button(text, callback)] for text, callback in items]
    if can_add:
        rows.append([_button("➕ Добавить TG-канал", SOURCE_ADD)])
    rows.append([_button("← В главное меню", "menu:main")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def source_add_cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button("← Отмена", SOURCE_ADD_CANCEL)],
        ]
    )


def source_add_confirm_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button("✅ Добавить", SOURCE_ADD_CONFIRM)],
            [_button("← Отмена", SOURCE_ADD_CANCEL)],
        ]
    )


def source_delete_confirm_keyboard(source_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    "🗑 Удалить",
                    f"{SOURCE_DELETE_CONFIRM_PREFIX}{source_id}",
                )
            ],
            [
                _button(
                    "← Оставить",
                    f"{SOURCE_DELETE_CANCEL_PREFIX}{source_id}",
                )
            ],
        ]
    )


__all__ = [
    "SOURCES_LIST",
    "SOURCE_ADD",
    "SOURCE_ADD_CONFIRM",
    "SOURCE_ADD_CANCEL",
    "SOURCE_DELETE_PREFIX",
    "SOURCE_DELETE_CONFIRM_PREFIX",
    "SOURCE_DELETE_CANCEL_PREFIX",
    "sources_list_keyboard",
    "source_add_cancel_keyboard",
    "source_add_confirm_keyboard",
    "source_delete_confirm_keyboard",
]

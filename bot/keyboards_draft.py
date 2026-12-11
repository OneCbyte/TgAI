from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def draft_keyboard(
    draft_id: int,
    *,
    allow_stylize: bool = False,
    allow_restore: bool = False,
) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text="✅ Опубликовать",
                callback_data=f"draft:approve:{draft_id}",
            ),
            InlineKeyboardButton(
                text="❌ Отклонить",
                callback_data=f"draft:reject:{draft_id}",
            ),
        ],
        [
            InlineKeyboardButton(
                text="✏️ Редактировать",
                callback_data=f"draft:edit:{draft_id}",
            )
        ],
    ]
    if allow_stylize:
        rows.append(
            [
                InlineKeyboardButton(
                    text="🎨 Подогнать под стилизацию (ИИ)",
                    callback_data=f"draft:stylize:{draft_id}",
                )
            ]
        )
    if allow_restore:
        rows.append(
            [
                InlineKeyboardButton(
                    text="↩️ Вернуть исходный текст",
                    callback_data=f"draft:restore:{draft_id}",
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def edit_draft_keyboard(draft_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✖️ Отмена",
                    callback_data=f"draft:edit_cancel:{draft_id}",
                )
            ]
        ]
    )


def closed_keyboard(label: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=label, callback_data="noop")]
        ]
    )

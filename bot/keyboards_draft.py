from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def draft_keyboard(
    draft_id: int,
    *,
    allow_stylize: bool = False,
) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text="✅ Approve",
                callback_data=f"draft:approve:{draft_id}",
            ),
            InlineKeyboardButton(
                text="❌ Reject",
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
    return InlineKeyboardMarkup(inline_keyboard=rows)


def closed_keyboard(label: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=label, callback_data="noop")]
        ]
    )

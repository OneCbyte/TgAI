from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def draft_keyboard(draft_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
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
    )


def closed_keyboard(label: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=label, callback_data="noop")]
        ]
    )

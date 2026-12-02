from aiogram.exceptions import TelegramBadRequest


async def safe_edit_text(message, text: str, **kwargs):
    try:
        return await message.edit_text(text, **kwargs)
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return None
        return await message.answer(text, **kwargs)


async def safe_edit_reply_markup(message, **kwargs):
    try:
        return await message.edit_reply_markup(**kwargs)
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return None
        return await message.answer(**kwargs)


def callback_int(data: str, index: int) -> int | None:
    try:
        return int(data.split(":")[index])
    except (ValueError, IndexError):
        return None


__all__ = ["callback_int", "safe_edit_reply_markup", "safe_edit_text"]

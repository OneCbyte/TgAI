from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest

from bot.ui import callback_int, safe_edit_text


@pytest.mark.asyncio
async def test_safe_edit_text_ignores_not_modified():
    message = AsyncMock()
    message.edit_text = AsyncMock(
        side_effect=TelegramBadRequest(None, "Bad Request: message is not modified")
    )

    await safe_edit_text(message, "same")

    message.answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_safe_edit_text_falls_back_to_answer():
    message = AsyncMock()
    message.edit_text = AsyncMock(
        side_effect=TelegramBadRequest(None, "Bad Request: message can't be edited")
    )

    await safe_edit_text(message, "fallback", parse_mode="HTML")

    message.answer.assert_awaited_once_with("fallback", parse_mode="HTML")


def test_callback_int_handles_bad_data():
    assert callback_int("draft:approve:12", 2) == 12
    assert callback_int("draft:approve", 2) is None
    assert callback_int("draft:approve:abc", 2) is None

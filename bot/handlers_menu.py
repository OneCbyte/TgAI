import contextlib

from aiogram import F, Router, types
from aiogram.fsm.context import FSMContext

from bot.keyboards import EXIT_CALLBACK


router = Router()


@router.callback_query(F.data == EXIT_CALLBACK)
async def close_menu(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await state.clear()
    if callback.message is not None:
        try:
            await callback.message.edit_text(
                "🚪 <b>Меню закрыто</b>\n\n"
                "<i>Открыть снова: /start.</i>",
                parse_mode="HTML",
            )
        except Exception:
            with contextlib.suppress(Exception):
                await callback.message.edit_reply_markup(reply_markup=None)
    await callback.answer("Меню закрыто")


__all__ = ["router"]

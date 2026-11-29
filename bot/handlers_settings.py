from aiogram import F, Router, types
from aiogram.fsm.context import FSMContext

from bot.deps import session_factory
from bot.keyboards import (
    collect_interval_keyboard,
    generate_interval_keyboard,
    mode_keyboard,
    topics_keyboard,
)
from bot.states import SettingsStates
from db import repos


router = Router()


@router.callback_query(F.data.startswith("topic:"), SettingsStates.choosing_topics)
async def toggle_topic(callback: types.CallbackQuery, state: FSMContext) -> None:
    topic_code = callback.data.split(":", 1)[1]
    data = await state.get_data()
    selected = set(data.get("topics", []))

    if topic_code == "all":
        if topic_code in selected:
            selected.remove(topic_code)
        else:
            selected = {topic_code}
    else:
        selected.discard("all")
        if topic_code in selected:
            selected.remove(topic_code)
        else:
            selected.add(topic_code)
    await state.update_data(topics=list(selected))

    async with session_factory() as session:
        topics = await repos.get_active_topics(session)

    await callback.message.edit_reply_markup(
        reply_markup=topics_keyboard(selected, topics)
    )
    await callback.answer()


@router.callback_query(F.data == "topics:done", SettingsStates.choosing_topics)
async def finish_topic_selection(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    selected = set(data.get("topics", []))
    channel_label = data.get("channel_label", "текущий канал")
    if not selected:
        await callback.answer(
            f"Канал «{channel_label}»: выбери хотя бы одну тему",
            show_alert=True,
        )
        return

    await state.set_state(SettingsStates.choosing_collect_interval)
    await callback.message.edit_text(
        f"Текущий канал: «{channel_label}». Как часто СОБИРАТЬ новости?"
    )
    await callback.message.edit_reply_markup(
        reply_markup=collect_interval_keyboard()
    )
    await callback.answer()


@router.callback_query(
    F.data.startswith("cint:"),
    SettingsStates.choosing_collect_interval,
)
async def choose_collect_interval(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    seconds = int(callback.data.split(":")[1])
    data = await state.get_data()
    channel_label = data.get("channel_label", "текущий канал")
    await state.update_data(collect_interval_sec=seconds)
    await state.set_state(SettingsStates.choosing_generate_interval)
    await callback.message.edit_text(
        f"Текущий канал: «{channel_label}». Как часто ГЕНЕРИРОВАТЬ посты?"
    )
    await callback.message.edit_reply_markup(
        reply_markup=generate_interval_keyboard()
    )
    await callback.answer()


@router.callback_query(
    F.data.startswith("gint:"),
    SettingsStates.choosing_generate_interval,
)
async def choose_generate_interval(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    seconds = int(callback.data.split(":")[1])
    data = await state.get_data()
    channel_label = data.get("channel_label", "текущий канал")
    await state.update_data(generate_interval_sec=seconds)
    await state.set_state(SettingsStates.choosing_mode)
    await callback.message.edit_text(
        f"Текущий канал: «{channel_label}». Режим публикации?"
    )
    await callback.message.edit_reply_markup(reply_markup=mode_keyboard())
    await callback.answer()


@router.callback_query(F.data.startswith("mode:"), SettingsStates.choosing_mode)
async def choose_mode(callback: types.CallbackQuery, state: FSMContext) -> None:
    mode = callback.data.split(":")[1]
    data = await state.get_data()
    channel_id = data["channel_id"]
    channel_label = data.get("channel_label", "текущий канал")
    topic_codes = data.get("topics", [])
    collect_interval_sec = data.get("collect_interval_sec", 60)
    generate_interval_sec = data.get("generate_interval_sec", 900)

    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=callback.from_user.id,
            tg_chat_id=callback.message.chat.id,
            username=callback.from_user.username,
            first_name=callback.from_user.first_name,
        )
        try:
            await repos.require_role(
                session,
                client_id,
                channel_id,
                roles=("owner",),
            )
        except repos.AccessDenied:
            await session.rollback()
            await state.clear()
            await callback.answer(
                f"Канал «{channel_label}»: изменять настройки может только владелец.",
                show_alert=True,
            )
            return
        await repos.save_settings(
            session,
            channel_id,
            mode=mode,
            collect_interval_sec=collect_interval_sec,
            generate_interval_sec=generate_interval_sec,
        )
        await repos.set_channel_topics(session, channel_id, topic_codes)
        await repos.upsert_job(session, channel_id, status="scheduled")
        await session.commit()

    await state.clear()
    await callback.message.edit_text(
        f"Настройка канала «{channel_label}» завершена ✅ "
        "Воркер скоро начнёт сбор и генерацию по выбранным темам."
    )
    await callback.answer()


__all__ = ["router"]

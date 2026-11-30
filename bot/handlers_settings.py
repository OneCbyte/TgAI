from datetime import time

from aiogram import F, Router, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext

from bot.deps import session_factory
from bot.keyboards import (
    collect_interval_keyboard,
    generate_batch_keyboard,
    generate_interval_keyboard,
    mode_keyboard,
    quiet_keyboard,
    source_links_keyboard,
    topics_keyboard,
)
from bot.states import SettingsStates
from db import repos
from db.session import utcnow


router = Router()


def _source_links_label(show_source_links: int | bool | None) -> str:
    return "✅ Показывать" if show_source_links else "❌ Не показывать"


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
    collect_interval_sec = int(data.get("collect_interval_sec") or 60)
    await callback.message.edit_text(
        f"Текущий канал: «{channel_label}». Как часто СОБИРАТЬ новости?"
    )
    await callback.message.edit_reply_markup(
        reply_markup=collect_interval_keyboard(collect_interval_sec)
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
    action = callback.data.split(":", 1)[1]
    data = await state.get_data()
    channel_label = data.get("channel_label", "текущий канал")
    if action == "done":
        await state.set_state(SettingsStates.choosing_generate_interval)
        generate_interval_sec = int(data.get("generate_interval_sec") or 900)
        await callback.message.edit_text(
            f"Текущий канал: «{channel_label}». Как часто ГЕНЕРИРОВАТЬ посты?"
        )
        await callback.message.edit_reply_markup(
            reply_markup=generate_interval_keyboard(generate_interval_sec)
        )
        await callback.answer()
        return

    seconds = int(action)
    await state.update_data(collect_interval_sec=seconds)
    await callback.message.edit_reply_markup(
        reply_markup=collect_interval_keyboard(seconds)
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
    action = callback.data.split(":", 1)[1]
    data = await state.get_data()
    channel_label = data.get("channel_label", "текущий канал")
    if action == "done":
        await state.set_state(SettingsStates.choosing_generate_batch)
        batch_size = int(data.get("generate_batch_size") or 5)
        await callback.message.edit_text(
            f"Текущий канал: «{channel_label}». "
            "Сколько черновиков создавать за цикл?\n"
            "Для авто-режима всегда 1, для ручного — до 5."
        )
        await callback.message.edit_reply_markup(
            reply_markup=generate_batch_keyboard(batch_size)
        )
        await callback.answer()
        return

    seconds = int(action)
    await state.update_data(generate_interval_sec=seconds)
    await callback.message.edit_reply_markup(
        reply_markup=generate_interval_keyboard(seconds)
    )
    await callback.answer()


@router.callback_query(
    F.data.startswith("gbatch:"),
    SettingsStates.choosing_generate_batch,
)
async def choose_generate_batch(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    action = callback.data.split(":", 1)[1]
    data = await state.get_data()
    channel_label = data.get("channel_label", "текущий канал")
    if action == "done":
        await state.set_state(SettingsStates.choosing_mode)
        await callback.message.edit_text(
            f"Текущий канал: «{channel_label}». Режим публикации?"
        )
        await callback.message.edit_reply_markup(reply_markup=mode_keyboard())
        await callback.answer()
        return

    batch_size = int(action)
    await state.update_data(generate_batch_size=batch_size)
    await callback.message.edit_reply_markup(
        reply_markup=generate_batch_keyboard(batch_size)
    )
    await callback.answer()


@router.callback_query(F.data.startswith("mode:"), SettingsStates.choosing_mode)
async def choose_mode(callback: types.CallbackQuery, state: FSMContext) -> None:
    mode = callback.data.split(":")[1]
    await state.update_data(mode=mode)
    data = await state.get_data()
    channel_label = data.get("channel_label", "текущий канал")
    await state.set_state(SettingsStates.choosing_quiet)
    await callback.message.edit_text(
        f"Текущий канал: «{channel_label}». Включать тихие часы (не публиковать)?"
    )
    await callback.message.edit_reply_markup(reply_markup=quiet_keyboard())
    await callback.answer()


@router.callback_query(F.data.startswith("quiet:"), SettingsStates.choosing_quiet)
async def choose_quiet(callback: types.CallbackQuery, state: FSMContext) -> None:
    option = callback.data.split(":")[1]
    data = await state.get_data()
    channel_label = data.get("channel_label", "текущий канал")

    quiet_enabled = 0
    quiet_from = None
    quiet_to = None
    if option == "2308":
        quiet_enabled = 1
        quiet_from = time(23, 0)
        quiet_to = time(8, 0)
    elif option == "0007":
        quiet_enabled = 1
        quiet_from = time(0, 0)
        quiet_to = time(7, 0)
    await state.update_data(
        quiet_enabled=quiet_enabled,
        quiet_from=quiet_from.isoformat() if quiet_from else None,
        quiet_to=quiet_to.isoformat() if quiet_to else None,
    )
    await state.set_state(SettingsStates.choosing_source_links)
    show_source_links = 1 if data.get("show_source_links") else 0
    await callback.message.edit_text(
        f"Текущий канал: «{channel_label}». "
        "Показывать внизу поста ссылку на источник?\n"
        f"Сейчас: {_source_links_label(show_source_links)}"
    )
    await callback.message.edit_reply_markup(
        reply_markup=source_links_keyboard(show_source_links)
    )
    await callback.answer()


@router.callback_query(
    F.data == "slinks:toggle",
    SettingsStates.choosing_source_links,
)
async def toggle_source_links(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    show_source_links = 0 if data.get("show_source_links") else 1
    await state.update_data(show_source_links=show_source_links)
    channel_label = data.get("channel_label", "текущий канал")
    await callback.message.edit_text(
        f"Текущий канал: «{channel_label}». "
        "Показывать внизу поста ссылку на источник?\n"
        f"Сейчас: {_source_links_label(show_source_links)}",
        reply_markup=source_links_keyboard(show_source_links),
    )
    await callback.answer(
        "Ссылки включены" if show_source_links else "Ссылки выключены"
    )


@router.callback_query(
    F.data == "slinks:done",
    SettingsStates.choosing_source_links,
)
async def finish_source_links(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    show_source_links = 1 if data.get("show_source_links") else 0
    channel_id = data["channel_id"]
    channel_label = data.get("channel_label", "текущий канал")
    topic_codes = data.get("topics", [])
    collect_interval_sec = data.get("collect_interval_sec", 60)
    generate_interval_sec = data.get("generate_interval_sec", 900)
    generate_batch_size = int(data.get("generate_batch_size") or 5)
    mode = data.get("mode", "manual")
    quiet_enabled = data.get("quiet_enabled", 0)
    quiet_from_raw = data.get("quiet_from")
    quiet_to_raw = data.get("quiet_to")
    quiet_from = (
        time.fromisoformat(quiet_from_raw) if quiet_from_raw else None
    )
    quiet_to = time.fromisoformat(quiet_to_raw) if quiet_to_raw else None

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
            generate_batch_size=generate_batch_size,
            quiet_enabled=quiet_enabled,
            quiet_from=quiet_from,
            quiet_to=quiet_to,
            show_source_links=show_source_links,
        )
        await repos.set_channel_topics(session, channel_id, topic_codes)
        await repos.set_job_status(
            session,
            channel_id,
            status="scheduled",
            next_run_at=utcnow(),
        )
        await session.commit()

    if quiet_enabled and quiet_from and quiet_to:
        quiet_label = (
            f"тихие часы {quiet_from.strftime('%H:%M')}–"
            f"{quiet_to.strftime('%H:%M')}"
        )
    else:
        quiet_label = "тихие часы выключены"
    links_label = _source_links_label(show_source_links)
    batch_label = (
        f", драфтов/цикл: {generate_batch_size}" if mode == "manual" else ""
    )

    await state.clear()
    await callback.message.edit_text(
        f"Настройка канала «{channel_label}» завершена ✅ "
        f"Режим: {mode}{batch_label}, {quiet_label}, "
        f"ссылки: {links_label}. "
        "Воркер скоро начнёт сбор и генерацию по выбранным темам."
    )
    await callback.answer()


@router.message(Command("sleep"))
async def cmd_sleep(message: types.Message, state: FSMContext) -> None:
    await state.clear()
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=message.from_user.id,
            tg_chat_id=message.chat.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        channel = await repos.resolve_active_channel(session, client_id)
        if channel is None:
            await session.commit()
            await message.answer("Сначала выбери канал: /connect или /list")
            return
        try:
            await repos.require_role(
                session,
                client_id,
                channel.id,
                roles=("owner",),
            )
        except repos.AccessDenied:
            await session.commit()
            await message.answer(
                f"Канал «{channel.title or channel.username}»: "
                "переключать режим сна может только владелец."
            )
            return

        settings = await repos.get_channel_settings(session, channel.id)
        current = settings.sleep_enabled if settings else 0
        sleep_enabled = 0 if current else 1
        await repos.save_settings(
            session,
            channel.id,
            sleep_enabled=sleep_enabled,
        )
        if not sleep_enabled and channel.status == "active":
            await repos.set_job_status(
                session,
                channel.id,
                status="scheduled",
                next_run_at=utcnow(),
            )
        await session.commit()
        channel_label = channel.title or channel.username or str(channel.id)

    if sleep_enabled:
        await message.answer(
            f"😴 Канал «{channel_label}»: режим сна включён.\n"
            "Новые посты автоматически не генерируются, сбор новостей "
            "продолжается. /new_post и ручное согласование доступны.\n"
            "Выключить: /sleep"
        )
    else:
        await message.answer(
            f"☀️ Канал «{channel_label}»: режим сна выключен. "
            "Генерация возобновлена, ближайший цикл запустится сразу."
        )


__all__ = ["router"]

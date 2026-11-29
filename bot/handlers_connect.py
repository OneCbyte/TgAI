import logging
from urllib.parse import urlparse

from aiogram import Bot, F, Router, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext

from bot.deps import session_factory
from bot.keyboards import topics_keyboard
from bot.states import ConnectStates, SettingsStates
from db import repos


logger = logging.getLogger(__name__)
router = Router()


async def _start_settings(
    message: types.Message,
    state: FSMContext,
    channel_id: int,
) -> None:
    await state.update_data(channel_id=channel_id)
    await state.set_state(SettingsStates.choosing_topics)

    async with session_factory() as session:
        topics = await repos.get_active_topics(session)

    await message.answer(
        "Выбери темы (можно несколько):",
        reply_markup=topics_keyboard(selected_codes=set(), topics=topics),
    )


@router.message(Command("start"))
async def cmd_start(message: types.Message) -> None:
    async with session_factory() as session:
        await repos.upsert_client(
            session,
            tg_user_id=message.from_user.id,
            tg_chat_id=message.chat.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        await session.commit()

    await message.answer(
        "Привет! Я AI-ассистент для твоего TG-канала. "
        "Подключи канал командой /connect."
    )


@router.message(Command("connect"))
async def cmd_connect(message: types.Message, state: FSMContext) -> None:
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=message.from_user.id,
            tg_chat_id=message.chat.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        await session.commit()

    await state.update_data(client_id=client_id)
    await state.set_state(ConnectStates.waiting_username)
    await message.answer(
        "Пришли @username ПУБЛИЧНОГО канала, который хочешь подключить."
    )


@router.message(ConnectStates.waiting_username)
async def process_channel_username(
    message: types.Message,
    state: FSMContext,
    bot: Bot,
) -> None:
    raw_input = (message.text or "").strip()
    parsed_url = urlparse(raw_input)
    if parsed_url.scheme in {"http", "https"} and parsed_url.netloc.lower() in {
        "t.me",
        "www.t.me",
    }:
        username = parsed_url.path.strip("/").split("/", 1)[0]
    else:
        username = raw_input.lstrip("@").strip()

    try:
        chat = await bot.get_chat("@" + username)
    except Exception:
        logger.exception("Не удалось получить Telegram-канал для username=%s", username)
        await message.answer(
            "Канал не найден. Проверь @username, он должен быть публичным."
        )
        return

    if chat.type != "channel":
        await message.answer("Это не канал.")
        return

    try:
        member = await bot.get_chat_member(chat.id, bot.id)
    except Exception:
        logger.exception("Не удалось проверить права бота в канале %s", chat.id)
        await message.answer(
            "У меня нет права публиковать. Добавь меня админом канала "
            "с правом публикации и пришли @username ещё раз."
        )
        return

    can_post = member.status == "administrator" and bool(
        getattr(member, "can_post_messages", False)
    )
    if not can_post:
        await message.answer(
            "У меня нет права публиковать. Добавь меня админом канала "
            "с правом публикации и пришли @username ещё раз."
        )
        return

    data = await state.get_data()
    client_id = data["client_id"]

    async with session_factory() as session:
        try:
            channel_id = await repos.bind_channel(
                session,
                client_id,
                chat.id,
                username="@" + username,
                title=chat.title,
            )
        except repos.ChannelAlreadyBound:
            await message.answer(
                "Канал уже подключён к другому владельцу. "
                "Пусть он отвяжет его через /unlink."
            )
            await state.clear()
            return

        await repos.save_settings(
            session,
            channel_id,
            mode="manual",
            collect_interval_sec=60,
            generate_interval_sec=900,
        )
        await session.commit()

    await state.update_data(channel_id=channel_id)
    await message.answer(f"Канал «{chat.title}» подключён ✅ Теперь настроим его.")
    await _start_settings(message, state, channel_id)


@router.message(Command("unlink"))
async def cmd_unlink(message: types.Message, state: FSMContext) -> None:
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=message.from_user.id,
            tg_chat_id=message.chat.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        channel = await repos.get_channel_by_client_id(session, client_id)

        if channel is None:
            await session.commit()
            await message.answer("У тебя нет подключённого канала.")
            return

        await session.delete(channel)
        await session.commit()

    await state.clear()
    await message.answer("Канал отвязан.")


@router.message(Command("settings"))
async def cmd_settings(message: types.Message, state: FSMContext) -> None:
    async with session_factory() as session:
        client_id = await repos.upsert_client(
            session,
            tg_user_id=message.from_user.id,
            tg_chat_id=message.chat.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        channel = await repos.get_channel_by_client_id(session, client_id)
        channel_id = channel.id if channel is not None else None
        await session.commit()

    if channel_id is None:
        await message.answer("Сначала подключи канал: /connect")
        return

    await _start_settings(message, state, channel_id)

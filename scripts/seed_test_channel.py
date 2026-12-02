import asyncio
import os

from db import repos
from db.session import make_engine, make_session_factory
from scripts._safety import require_test_database


async def main() -> None:
    require_test_database()
    engine = make_engine()
    session_factory = make_session_factory(engine)
    tg_user_id = int(os.getenv("TEST_TG_USER_ID", "1"))
    tg_chat_id = int(os.getenv("TEST_TG_CHAT_ID", "1"))

    try:
        async with session_factory() as session:
            client_id = await repos.upsert_client(
                session,
                tg_user_id=tg_user_id,
                tg_chat_id=tg_chat_id,
                username="test",
            )
            if tg_chat_id == 1:
                await repos.mark_client_blocked(session, tg_chat_id)

            channel = await repos.get_channel_by_tg_id(
                session,
                tg_channel_id=-1001234567890,
            )
            if channel is not None:
                channel_id = channel.id
            else:
                channel_id = await repos.bind_channel(
                    session,
                    client_id=client_id,
                    tg_channel_id=-1001234567890,
                    username="tgai_test",
                    title="Test",
                )

            await repos.save_settings(
                session,
                channel_id,
                mode="manual",
                collect_interval_sec=120,
                generate_interval_sec=900,
            )
            await repos.set_channel_topics(
                session,
                channel_id,
                ["russia", "economics"],
            )
            await repos.upsert_job(session, channel_id, status="scheduled")
            await session.commit()

        print(f"Тестовый канал готов: channel_id={channel_id}")
        if tg_chat_id == 1:
            print(
                "Тестовый клиент помечен blocked: Telegram не может доставить "
                "ему превью. Для живой проверки задай TEST_TG_CHAT_ID."
            )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

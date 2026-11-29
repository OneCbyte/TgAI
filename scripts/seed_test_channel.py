import asyncio

from db import repos
from db.session import make_engine, make_session_factory


async def main() -> None:
    engine = make_engine()
    session_factory = make_session_factory(engine)

    try:
        async with session_factory() as session:
            client_id = await repos.upsert_client(
                session,
                tg_user_id=1,
                tg_chat_id=1,
                username="test",
            )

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
                collect_interval_sec=30,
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
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

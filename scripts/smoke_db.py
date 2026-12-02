import asyncio
from uuid import uuid4

from contracts.news import NewsItem, NewsSource
from db import repos
from db.session import make_engine, make_session_factory, utcnow
from scripts._safety import require_test_database


async def main() -> None:
    require_test_database()
    engine = make_engine()
    session_factory = make_session_factory(engine)

    try:
        async with session_factory() as session:
            # 1) upsert клиента идемпотентный
            first_client_id = await repos.upsert_client(
                session,
                tg_user_id=111,
                tg_chat_id=111,
                username="test",
            )
            await session.commit()

            second_client_id = await repos.upsert_client(
                session,
                tg_user_id=111,
                tg_chat_id=111,
                username="test",
            )
            await session.commit()

            assert first_client_id == second_client_id, (
                f"upsert не идемпотентен: {first_client_id} != {second_client_id}"
            )
            print(f"✓ upsert_client идемпотентен, id={first_client_id}")

            # 2) вставка новости + дедуп
            fetched_at = utcnow()
            item = NewsItem(
                source_code=NewsSource.LENTA,
                external_id=f"smoke-{uuid4().hex}",
                topic_code="russia",
                url="https://x",
                title="Title",
                body="Body",
                image_url=None,
                published_at=fetched_at,
                fetched_at=fetched_at,
            )

            first_inserted = await repos.upsert_news_item(session, item)
            await session.commit()
            second_inserted = await repos.upsert_news_item(session, item)
            await session.commit()

            assert first_inserted is True and second_inserted is False, (
                f"дедуп сломан: {first_inserted}, {second_inserted}"
            )

            same_article_other_topic = item.model_copy(
                update={"topic_code": "all"}
            )
            assert await repos.upsert_news_item(
                session,
                same_article_other_topic,
            ) is True
            await session.commit()
            print(
                "✓ дедуп news_items по UK(source_id, external_id, topic_id) "
                "работает"
            )

            # 3) счётчик по топикам
            counts = await repos.count_news_by_topic(session)
            print(f"✓ count_news_by_topic: {counts}")
            assert counts.get("russia", 0) >= 1
    finally:
        await engine.dispose()

    print("\n✅ БЛОК 3 ГОТОВ")


if __name__ == "__main__":
    asyncio.run(main())

import asyncio

from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from config import settings
from db.models import Source, Topic


SOURCES = [
    {"code": "lenta", "kind": "web_api", "is_enabled": 1},
    {"code": "tg_preset", "kind": "telegram", "is_enabled": 1},
    {"code": "news_tbd", "kind": "tbd", "is_enabled": 0},
]

TOPICS = [
    {
        "code": "all",
        "name_ru": "Все рубрики",
        "section": "news",
        "lenta_rubric": "0",
        "sort_order": 0,
    },
    {
        "code": "russia",
        "name_ru": "Россия",
        "section": "news",
        "lenta_rubric": "1",
        "sort_order": 1,
    },
    {
        "code": "world",
        "name_ru": "Мир",
        "section": "news",
        "lenta_rubric": "2",
        "sort_order": 2,
    },
    {
        "code": "security",
        "name_ru": "Силовые структуры",
        "section": "news",
        "lenta_rubric": "3",
        "sort_order": 3,
    },
    {
        "code": "economy",
        "name_ru": "Экономика",
        "section": "news",
        "lenta_rubric": "4",
        "sort_order": 4,
    },
    {
        "code": "tech",
        "name_ru": "Наука и техника",
        "section": "news",
        "lenta_rubric": "5",
        "sort_order": 5,
    },
    {
        "code": "culture",
        "name_ru": "Культура",
        "section": "news",
        "lenta_rubric": "7",
        "sort_order": 6,
    },
    {
        "code": "sport",
        "name_ru": "Спорт",
        "section": "news",
        "lenta_rubric": "8",
        "sort_order": 7,
    },
]


async def seed_sources(session: AsyncSession) -> int:
    statement = mysql_insert(Source).values(SOURCES).prefix_with("IGNORE")
    result = await session.execute(statement)
    return max(result.rowcount or 0, 0)


async def seed_topics(session: AsyncSession) -> int:
    statement = mysql_insert(Topic).values(TOPICS).prefix_with("IGNORE")
    result = await session.execute(statement)
    return max(result.rowcount or 0, 0)


async def seed_preset_stub(session: AsyncSession) -> int:
    return 0


async def main() -> None:
    engine = create_async_engine(settings.mysql_dsn)
    session_factory = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    try:
        async with session_factory() as session:
            async with session.begin():
                sources_created = await seed_sources(session)
                topics_created = await seed_topics(session)
                preset_channels_created = await seed_preset_stub(session)

        total_created = sources_created + topics_created + preset_channels_created
        print(
            "Создано записей: "
            f"sources={sources_created}, "
            f"topics={topics_created}, "
            f"preset_channels={preset_channels_created}, "
            f"всего={total_created}"
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

import asyncio

from sqlalchemy import select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from config import settings
from db import repos
from db.models import Source, Topic
from scripts.seed_prompt_blocks import seed_prompt_blocks


SOURCES = [
    {
        "code": "lenta",
        "display_name": "Lenta.ru",
        "kind": "site",
        "poll_interval_sec": 120,
        "is_enabled": 1,
    },
    {
        "code": "rbc",
        "display_name": "РБК",
        "kind": "site",
        "poll_interval_sec": 120,
        "is_enabled": 1,
    },
]

TOPICS = [
    {
        "code": "all",
        "name_ru": "Все рубрики",
        "section": "news",
        "sort_order": 0,
    },
    {
        "code": "russia",
        "name_ru": "Россия",
        "section": "news",
        "sort_order": 1,
    },
    {
        "code": "world",
        "name_ru": "Мир",
        "section": "news",
        "sort_order": 2,
    },
    {
        "code": "ussr",
        "name_ru": "Бывший СССР",
        "section": "news",
        "sort_order": 3,
    },
    {
        "code": "economics",
        "name_ru": "Экономика",
        "section": "news",
        "sort_order": 4,
    },
    {
        "code": "science",
        "name_ru": "Наука и техника",
        "section": "news",
        "sort_order": 5,
    },
    {
        "code": "culture",
        "name_ru": "Культура",
        "section": "news",
        "sort_order": 6,
    },
    {
        "code": "media",
        "name_ru": "Интернет и СМИ",
        "section": "news",
        "sort_order": 7,
    },
    {
        "code": "sport",
        "name_ru": "Спорт",
        "section": "news",
        "sort_order": 8,
    },
    {
        "code": "life",
        "name_ru": "Из жизни",
        "section": "news",
        "sort_order": 9,
    },
    # Backward-compatible aliases (see db.repos.TOPIC_ALIASES).
    {
        "code": "security",
        "name_ru": "Силовые структуры (алиас)",
        "section": "news",
        "sort_order": 20,
    },
    {
        "code": "economy",
        "name_ru": "Экономика (алиас)",
        "section": "news",
        "sort_order": 21,
    },
    {
        "code": "tech",
        "name_ru": "Наука и техника (алиас)",
        "section": "news",
        "sort_order": 22,
    },
]

LENTA_TOPIC_RUBRICS = {
    "all": "0",
    "russia": "1",
    "world": "2",
    "ussr": "3",
    "economics": "4",
    "science": "5",
    "culture": "6",
    "media": "7",
    "sport": "8",
    "life": "9",
}

RBC_TOPIC_RUBRICS = {
    "all": "all",
    "economics": "economics",
    "science": "tech",
    "sport": "sport",
    "life": "society",
}


async def seed_sources(session: AsyncSession) -> int:
    statement = mysql_insert(Source).values(SOURCES)
    statement = statement.on_duplicate_key_update(
        display_name=statement.inserted.display_name,
        kind=statement.inserted.kind,
        poll_interval_sec=statement.inserted.poll_interval_sec,
    )
    result = await session.execute(statement)
    return max(result.rowcount or 0, 0)


async def seed_topics(session: AsyncSession) -> int:
    existing = set(await session.scalars(select(Topic.code)))
    rows = [topic for topic in TOPICS if topic["code"] not in existing]
    if not rows:
        return 0
    statement = mysql_insert(Topic).values(rows).prefix_with("IGNORE")
    result = await session.execute(statement)
    return max(result.rowcount or 0, 0)


async def seed_source_topic_rubrics(session: AsyncSession) -> int:
    for topic_code, rubric_code in LENTA_TOPIC_RUBRICS.items():
        await repos.upsert_source_topic(
            session,
            source_code="lenta",
            topic_code=topic_code,
            rubric_code=rubric_code,
        )

    if len(set(RBC_TOPIC_RUBRICS.values())) != len(RBC_TOPIC_RUBRICS):
        raise ValueError("RBC_TOPIC_RUBRICS contains duplicate rubric codes")
    for topic_code, rubric_code in RBC_TOPIC_RUBRICS.items():
        await repos.upsert_source_topic(
            session,
            source_code="rbc",
            topic_code=topic_code,
            rubric_code=rubric_code,
        )
    await repos.deactivate_source_topics_except(
        session,
        "rbc",
        set(RBC_TOPIC_RUBRICS.values()),
    )
    return len(LENTA_TOPIC_RUBRICS) + len(RBC_TOPIC_RUBRICS)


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
                mappings_created = await seed_source_topic_rubrics(session)
                prompt_blocks_changed = await seed_prompt_blocks(session)

        total_created = (
            sources_created
            + topics_created
            + mappings_created
            + prompt_blocks_changed
        )
        print(
            "Создано записей: "
            f"sources={sources_created}, "
            f"topics={topics_created}, "
            f"mappings={mappings_created}, "
            f"prompt_blocks={prompt_blocks_changed}, "
            f"всего={total_created}"
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

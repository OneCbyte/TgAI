"""Seed system prompt blocks and backfill channel selections.

Run via ``python -m scripts.seed_data`` or directly:
    python -m scripts.seed_prompt_blocks
"""

import asyncio
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from config import settings
from db import models as m


PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

PROMPT_BLOCK_DEFINITIONS = [
    {
        "kind": "style",
        "code": "news",
        "title": "Новостной",
        "file": "Style/news_style.txt",
        "sort_order": 10,
    },
    {
        "kind": "style",
        "code": "digest",
        "title": "Выжимка",
        "file": "Style/digest_style.txt",
        "sort_order": 20,
    },
    {
        "kind": "style",
        "code": "mixed",
        "title": "Смешанный",
        "file": "Style/mixed_style.txt",
        "sort_order": 30,
    },
    {
        "kind": "style",
        "code": "ruslish",
        "title": "Ruslish",
        "file": "Style/ruslish_style.txt",
        "sort_order": 40,
    },
    {
        "kind": "persona",
        "code": "correspondent",
        "title": "Корреспондент",
        "file": "Persona/correspondent_persona.txt",
        "sort_order": 10,
    },
    {
        "kind": "persona",
        "code": "zek",
        "title": "Зек",
        "file": "Persona/zek_persona.txt",
        "sort_order": 20,
    },
    {
        "kind": "persona",
        "code": "child",
        "title": "Ребёнок",
        "file": "Persona/child_persona.txt",
        "sort_order": 30,
    },
    {
        "kind": "persona",
        "code": "primitive",
        "title": "Первобытный",
        "file": "Persona/primitive_persona.txt",
        "sort_order": 40,
    },
    {
        "kind": "persona",
        "code": "zhirinovsky",
        "title": "Жириновский",
        "file": "Persona/zhirinovsky_persona.txt",
        "sort_order": 50,
    },
    {
        "kind": "emotion",
        "code": "aggressive",
        "title": "Агрессивный",
        "file": "Emotion/aggressive_emotion.txt",
        "sort_order": 10,
    },
    {
        "kind": "emotion",
        "code": "pessimistic",
        "title": "Пессимистичный",
        "file": "Emotion/pessimistic_emotion.txt",
        "sort_order": 20,
    },
    {
        "kind": "emotion",
        "code": "optimistic",
        "title": "Оптимистичный",
        "file": "Emotion/optimistic_emotion.txt",
        "sort_order": 30,
    },
    {
        "kind": "emotion",
        "code": "neutral",
        "title": "Нейтральный",
        "file": "Emotion/neutral_emotion.txt",
        "sort_order": 40,
    },
    {
        "kind": "emotion",
        "code": "no_emotion",
        "title": "Без эмоций",
        "file": "Emotion/no_emotion.txt",
        "sort_order": 50,
    },
]


def _load_prompt_file(relative_path: str) -> str:
    path = PROMPTS_DIR / relative_path
    if not path.exists():
        raise RuntimeError(f"Prompt file not found: {path}")
    return path.read_text(encoding="utf-8").strip()


SYSTEM_PROMPT_BLOCKS = [
    {
        "kind": definition["kind"],
        "code": definition["code"],
        "title": definition["title"],
        "body": _load_prompt_file(definition["file"]),
        "sort_order": definition["sort_order"],
    }
    for definition in PROMPT_BLOCK_DEFINITIONS
]


async def _system_block(
    session: AsyncSession,
    kind: str,
    code: str,
) -> m.PromptBlock | None:
    return await session.scalar(
        select(m.PromptBlock).where(
            m.PromptBlock.kind == kind,
            m.PromptBlock.code == code,
        )
    )


async def seed_prompt_blocks(session: AsyncSession) -> int:
    changed = 0
    for data in SYSTEM_PROMPT_BLOCKS:
        block = await _system_block(session, data["kind"], data["code"])
        if block is None:
            session.add(
                m.PromptBlock(
                    kind=data["kind"],
                    code=data["code"],
                    title=data["title"],
                    body=data["body"],
                    is_system=1,
                    channel_id=None,
                    sort_order=data["sort_order"],
                    version=1,
                    is_active=1,
                )
            )
            changed += 1
            continue
        if block.body != data["body"] or block.title != data["title"]:
            block.title = data["title"]
            block.body = data["body"]
            block.version += 1
            changed += 1

    await session.flush()

    # "Детская передача" удалена из проекта полностью. Чистим старые
    # style/persona-блоки и возвращаем затронутые каналы к безопасным
    # значениям: style → news, persona → не выбрана.
    legacy_style = await _system_block(session, "style", "kids_tv")
    legacy_persona = await _system_block(session, "persona", "kids_tv")
    news_style = await _system_block(session, "style", "news")

    if legacy_style is not None:
        rows = await session.scalars(
            select(m.ChannelSetting).where(
                m.ChannelSetting.style_block_id == legacy_style.id
            )
        )
        for settings_row in rows:
            settings_row.style_block_id = (
                news_style.id if news_style is not None else None
            )
            changed += 1
        await session.delete(legacy_style)
        changed += 1

    if legacy_persona is not None:
        rows = await session.scalars(
            select(m.ChannelSetting).where(
                m.ChannelSetting.persona_block_id == legacy_persona.id
            )
        )
        for settings_row in rows:
            settings_row.persona_block_id = None
            changed += 1
        await session.delete(legacy_persona)
        changed += 1

    await session.flush()
    return changed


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
                changed = await seed_prompt_blocks(session)
        print(f"Prompt blocks created/updated: {changed}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

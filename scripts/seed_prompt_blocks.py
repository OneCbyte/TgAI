"""Seed system prompt blocks and backfill channel selections.

Run via ``python -m scripts.seed_data`` or directly:
    python -m scripts.seed_prompt_blocks
"""

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from config import settings
from db import models as m


SYSTEM_PROMPT_BLOCKS = [
    {
        "kind": "style",
        "code": "news",
        "title": "Новостной",
        "body": (
            "Пиши строго новостным стилем: только факты, без оценок и эмоций."
        ),
        "sort_order": 10,
    },
    {
        "kind": "style",
        "code": "digest",
        "title": "Выжимка",
        "body": (
            "Сначала название темы, затем объясни простыми словами, "
            "как другу, что произошло."
        ),
        "sort_order": 20,
    },
    {
        "kind": "style",
        "code": "mixed",
        "title": "Смешанный",
        "body": (
            "Напиши новость, а в конце добавь короткий эмоциональный "
            "комментарий."
        ),
        "sort_order": 30,
    },
    {
        "kind": "style",
        "code": "kids_tv",
        "title": "Детская передача",
        "body": (
            "Пиши как ведущий детской телепередачи: простыми словами, "
            "дружелюбно и с лёгкой интонацией, объясняй сложное через "
            "понятные примеры. Сохраняй факты и не добавляй вымышленные детали."
        ),
        "sort_order": 40,
    },
    {
        "kind": "persona",
        "code": "correspondent",
        "title": "Корреспондент",
        "body": (
            "Говори как корреспондент: нейтрально, по делу, с опорой "
            "на факты."
        ),
        "sort_order": 10,
    },
    {
        "kind": "persona",
        "code": "zek",
        "title": "Зек",
        "body": (
            "Пиши от лица человека, отбывающего длительный срок: "
            "грубовато, с тюремным жаргоном, но без оскорблений."
        ),
        "sort_order": 20,
    },
    {
        "kind": "persona",
        "code": "child",
        "title": "Ребёнок",
        "body": (
            "Пиши как ребёнок: простыми словами, наивно, "
            "с детскими сравнениями."
        ),
        "sort_order": 30,
    },
    {
        "kind": "persona",
        "code": "primitive",
        "title": "Первобытный",
        "body": (
            "Пиши предельно просто, короткими фразами, "
            "как древний человек."
        ),
        "sort_order": 40,
    },
    {
        "kind": "emotion",
        "code": "aggressive",
        "title": "Агрессивный",
        "body": "Тон резкий, агрессивный.",
        "sort_order": 10,
    },
    {
        "kind": "emotion",
        "code": "pessimistic",
        "title": "Пессимистичный",
        "body": "Тон меланхоличный, пессимистичный.",
        "sort_order": 20,
    },
    {
        "kind": "emotion",
        "code": "optimistic",
        "title": "Оптимистичный",
        "body": "Тон весёлый, оптимистичный.",
        "sort_order": 30,
    },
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


async def _custom_block(
    session: AsyncSession,
    *,
    kind: str,
    channel_id: int,
    client_id: int | None,
    title: str,
    body: str,
) -> m.PromptBlock:
    code = f"custom_{kind}_{channel_id}"
    block = await _system_block(session, kind, code)
    if block is None:
        block = m.PromptBlock(
            kind=kind,
            code=code,
            title=title,
            body=body,
            is_system=0,
            channel_id=channel_id,
            created_by_client_id=client_id,
            sort_order=100,
            version=1,
            is_active=1,
        )
        session.add(block)
        await session.flush()
    else:
        block.title = title
        block.body = body
        block.is_active = 1
        block.channel_id = channel_id
    return block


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
    return changed


async def backfill_channel_prompt_blocks(session: AsyncSession) -> int:
    changed = 0
    rows = await session.scalars(select(m.ChannelSetting))
    for settings_row in rows:
        if settings_row.style_block_id is None:
            style_code = settings_row.post_style
            if style_code == "custom":
                if settings_row.post_style_prompt:
                    block = await _custom_block(
                        session,
                        kind="style",
                        channel_id=settings_row.channel_id,
                        client_id=None,
                        title="Свой стиль",
                        body=settings_row.post_style_prompt,
                    )
                    settings_row.style_block_id = block.id
                    changed += 1
                else:
                    style_code = "news"
            if settings_row.style_block_id is None:
                block = await _system_block(session, "style", style_code)
                if block is None:
                    block = await _system_block(session, "style", "news")
                if block is not None:
                    settings_row.style_block_id = block.id
                    changed += 1

        if settings_row.emotion_block_id is None:
            emotion_code = settings_row.post_emotion
            if emotion_code == "custom":
                if settings_row.post_emotion_prompt:
                    block = await _custom_block(
                        session,
                        kind="emotion",
                        channel_id=settings_row.channel_id,
                        client_id=None,
                        title="Свой тон",
                        body=settings_row.post_emotion_prompt,
                    )
                    settings_row.emotion_block_id = block.id
                    changed += 1
            elif emotion_code == "melancholic":
                block = await _system_block(
                    session,
                    "emotion",
                    "pessimistic",
                )
                if block is not None:
                    settings_row.emotion_block_id = block.id
                    changed += 1
            elif emotion_code == "cheerful":
                block = await _system_block(
                    session,
                    "emotion",
                    "optimistic",
                )
                if block is not None:
                    settings_row.emotion_block_id = block.id
                    changed += 1
            elif emotion_code == "aggressive":
                block = await _system_block(
                    session,
                    "emotion",
                    "aggressive",
                )
                if block is not None:
                    settings_row.emotion_block_id = block.id
                    changed += 1

    return changed


async def seed_and_backfill(session: AsyncSession) -> int:
    seeded = await seed_prompt_blocks(session)
    backfilled = await backfill_channel_prompt_blocks(session)
    return seeded + backfilled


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
                changed = await seed_and_backfill(session)
        print(f"Prompt blocks created/updated/backfilled: {changed}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

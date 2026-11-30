import pytest
from sqlalchemy import select

from db import models as m
from db import repos
from scripts.seed_prompt_blocks import (
    PROMPT_BLOCK_DEFINITIONS,
    SYSTEM_PROMPT_BLOCKS,
    _load_prompt_file,
    seed_and_backfill,
    seed_prompt_blocks,
)


def test_system_prompt_blocks_are_loaded_from_prompt_files():
    assert len(SYSTEM_PROMPT_BLOCKS) == len(PROMPT_BLOCK_DEFINITIONS)

    for definition, block in zip(
        PROMPT_BLOCK_DEFINITIONS,
        SYSTEM_PROMPT_BLOCKS,
    ):
        assert block["body"] == _load_prompt_file(definition["file"])
        assert block["body"]

    codes = {
        (block["kind"], block["code"])
        for block in SYSTEM_PROMPT_BLOCKS
    }
    assert ("style", "kids_tv") not in codes
    assert ("persona", "kids_tv") not in codes


@pytest.mark.asyncio
async def test_prompt_blocks_list_and_selection(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=980001,
            tg_channel_id=-100980000001,
        )
        system_blocks = await repos.list_prompt_blocks(
            session,
            "style",
            channel.id,
        )
        assert {block.code for block in system_blocks} >= {
            "news",
            "digest",
            "mixed",
        }
        assert "kids_tv" not in {
            block.code for block in system_blocks
        }

        custom_id = await repos.create_custom_prompt_block(
            session,
            channel_id=channel.id,
            kind="style",
            title="Свой стиль",
            body="CUSTOM STYLE",
        )
        await repos.set_channel_prompt_block(
            session,
            channel.id,
            "style",
            custom_id,
        )
        await session.commit()

        selection = await repos.get_channel_prompt_selection(
            session,
            channel.id,
        )
        assert selection["style"] is not None
        assert selection["style"].body == "CUSTOM STYLE"
        assert selection["persona"] is None
        assert selection["emotion"] is None


@pytest.mark.asyncio
async def test_system_personas_include_zhirinovsky(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=980005,
            tg_channel_id=-100980000005,
        )
        personas = await repos.list_prompt_blocks(
            session,
            "persona",
            channel.id,
        )
        await session.commit()

    by_code = {block.code: block for block in personas}
    assert "zhirinovsky" in by_code
    assert "kids_tv" not in by_code
    block = by_code["zhirinovsky"]
    assert block.title == "Жириновский"
    assert len(block.title) <= 32
    assert "Жириновского" in block.body
    assert "без мата" in block.body
    assert "не выдумывай" in block.body


@pytest.mark.asyncio
async def test_system_emotions_include_neutral_and_no_emotion(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=980007,
            tg_channel_id=-100980000007,
        )
        emotions = await repos.list_prompt_blocks(
            session,
            "emotion",
            channel.id,
        )
        await session.commit()

    by_code = {block.code: block for block in emotions}
    assert {
        "aggressive",
        "pessimistic",
        "optimistic",
        "neutral",
        "no_emotion",
    } <= set(by_code)
    assert by_code["neutral"].title == "Нейтральный"
    assert by_code["neutral"].body.startswith(
        "Эмоциональный тон: нейтральный"
    )
    assert by_code["no_emotion"].title == "Без эмоций"
    assert by_code["no_emotion"].body.startswith(
        "Эмоциональный тон: без эмоций"
    )


@pytest.mark.asyncio
async def test_seed_removes_legacy_kids_tv_blocks(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=980006,
            tg_channel_id=-100980000006,
        )
        legacy_style = m.PromptBlock(
            kind="style",
            code="kids_tv",
            title="Детская передача",
            body="legacy style",
            is_system=1,
            sort_order=999,
            version=1,
            is_active=1,
        )
        legacy_persona = m.PromptBlock(
            kind="persona",
            code="kids_tv",
            title="Детская передача",
            body="legacy persona",
            is_system=1,
            sort_order=999,
            version=1,
            is_active=1,
        )
        session.add_all([legacy_style, legacy_persona])
        await session.flush()
        await repos.save_settings(
            session,
            channel.id,
            post_style="news",
        )

        settings = await session.get(m.ChannelSetting, channel.id)
        settings.style_block_id = legacy_style.id
        settings.persona_block_id = legacy_persona.id
        await session.commit()

        await seed_prompt_blocks(session)
        await session.commit()

        remaining = await session.scalar(
            select(m.PromptBlock).where(m.PromptBlock.code == "kids_tv")
        )
        refreshed = await session.get(m.ChannelSetting, channel.id)

    assert remaining is None
    assert refreshed.persona_block_id is None
    assert refreshed.style_block_id != legacy_style.id


@pytest.mark.asyncio
async def test_prompt_block_delete_falls_back_to_system(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=980002,
            tg_channel_id=-100980000002,
        )
        custom_id = await repos.create_custom_prompt_block(
            session,
            channel_id=channel.id,
            kind="style",
            title="Свой стиль",
            body="CUSTOM STYLE",
        )
        await repos.set_channel_prompt_block(
            session,
            channel.id,
            "style",
            custom_id,
        )
        await repos.deactivate_prompt_block(session, custom_id)
        await repos.set_channel_prompt_block(
            session,
            channel.id,
            "style",
            None,
        )
        await session.commit()

        selection = await repos.get_channel_prompt_selection(
            session,
            channel.id,
        )
    assert selection["style"] is not None
    assert selection["style"].code == "news"


@pytest.mark.asyncio
async def test_seed_backfills_legacy_custom_prompts(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        channel = await make_channel(
            session,
            tg_user_id=980003,
            tg_channel_id=-100980000003,
        )
        await repos.save_settings(
            session,
            channel.id,
            post_style="custom",
            post_style_prompt="LEGACY STYLE",
            post_emotion="custom",
            post_emotion_prompt="LEGACY TONE",
        )
        await session.commit()

        await seed_and_backfill(session)
        await session.commit()

        selection = await repos.get_channel_prompt_selection(
            session,
            channel.id,
        )
    assert selection["style"] is not None
    assert selection["style"].body == "LEGACY STYLE"
    assert selection["emotion"] is not None
    assert selection["emotion"].body == "LEGACY TONE"


@pytest.mark.asyncio
async def test_system_prompt_block_cannot_be_deactivated(
    session_factory,
    make_channel,
):
    async with session_factory() as session:
        await make_channel(
            session,
            tg_user_id=980004,
            tg_channel_id=-100980000004,
        )
        block = await repos.get_prompt_block_by_code(
            session,
            "style",
            "news",
        )
        assert block is not None
        await repos.deactivate_prompt_block(session, block.id)
        await session.commit()
        refreshed = await session.get(m.PromptBlock, block.id)
    assert refreshed.is_active == 1

import pytest

from db import models as m
from db import repos
from scripts.seed_prompt_blocks import seed_and_backfill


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
            "kids_tv",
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

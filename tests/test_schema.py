import pytest
from sqlalchemy import inspect, text


EXPECTED_TABLES = {
    "clients",
    "channels",
    "channel_members",
    "channel_invites",
    "channel_settings",
    "client_preferences",
    "topics",
    "channel_topics",
    "sources",
    "source_topic_rubrics",
    "preset_channels",
    "preset_channel_topics",
    "jobs",
    "news_items",
    "image_cache",
    "news_analyses",
    "news_opinions",
    "drafts",
    "draft_previews",
    "publications",
    "notification_log",
}


@pytest.mark.asyncio
async def test_expected_tables_exist(engine):
    async with engine.connect() as conn:
        names = set(await conn.run_sync(lambda c: inspect(c).get_table_names()))
    missing = EXPECTED_TABLES - names
    assert not missing, f"missing tables: {sorted(missing)}"


@pytest.mark.asyncio
async def test_key_unique_constraints(engine):
    async with engine.connect() as conn:
        def collect(conn):
            insp = inspect(conn)
            return {
                table: [tuple(u["column_names"]) for u in insp.get_unique_constraints(table)]
                for table in (
                    "channel_members",
                    "draft_previews",
                    "drafts",
                    "publications",
                    "news_items",
                    "news_opinions",
                    "source_topic_rubrics",
                    "image_cache",
                )
            }

        uniques = await conn.run_sync(collect)

    assert ("channel_id", "client_id") in uniques["channel_members"]
    assert ("draft_id", "client_id") in uniques["draft_previews"]
    assert ("channel_id", "analysis_id") in uniques["drafts"]
    assert any(cols == ("draft_id",) for cols in uniques["publications"])
    assert ("source_id", "external_id") in uniques["news_items"]
    assert ("analysis_id", "position") in uniques["news_opinions"]
    assert ("source_id", "rubric_code") in uniques["source_topic_rubrics"]
    assert ("url_hash",) in uniques["image_cache"]


@pytest.mark.asyncio
async def test_phase_one_columns(engine):
    async with engine.connect() as conn:
        body_type = await conn.scalar(
            text(
                "SELECT DATA_TYPE FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_NAME = 'news_items' AND COLUMN_NAME = 'body'"
            )
        )
        sleep_default = await conn.scalar(
            text(
                "SELECT COLUMN_DEFAULT FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_NAME = 'channel_settings' "
                "AND COLUMN_NAME = 'sleep_enabled'"
            )
        )
        last_analyzed_type = await conn.scalar(
            text(
                "SELECT DATA_TYPE FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_NAME = 'topics' "
                "AND COLUMN_NAME = 'last_analyzed_at'"
            )
        )
        display_name_type = await conn.scalar(
            text(
                "SELECT DATA_TYPE FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_NAME = 'sources' "
                "AND COLUMN_NAME = 'display_name'"
            )
        )

    assert body_type == "mediumtext"
    assert sleep_default == "0"
    assert last_analyzed_type == "datetime"
    assert display_name_type == "varchar"


@pytest.mark.asyncio
async def test_database_charset_utf8mb4(engine):
    async with engine.connect() as conn:
        charset = await conn.scalar(
            text(
                "SELECT DEFAULT_CHARACTER_SET_NAME FROM information_schema.SCHEMATA "
                "WHERE SCHEMA_NAME = DATABASE()"
            )
        )
    assert charset == "utf8mb4"

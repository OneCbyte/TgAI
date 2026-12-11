import re
from pathlib import Path

import pytest
from sqlalchemy import inspect, text

from db.models import Base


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
    "telegram_sources",
    "channel_sources",
    "source_topic_rubrics",
    "prompt_blocks",
    "jobs",
    "news_items",
    "news_seen",
    "image_cache",
    "grouped_news",
    "grouped_news_sources",
    "consumption_journal",
    "event_history",
    "custom_topics",
    "custom_topic_topics",
    "grouped_news_topics",
    "custom_topic_feedback",
    "grouped_news_custom_topics",
    "drafts",
    "draft_previews",
    "publications",
    "notification_log",
    "llm_usage",
}

UML_DIR = Path(__file__).resolve().parent.parent / "uml_diagrams"
UML_DOMAIN_ERDS = {
    "NewsShifter ERD 1 users and channels.txt": {
        "clients",
        "client_preferences",
        "channels",
        "channel_members",
        "channel_invites",
    },
    "NewsShifter ERD 2 settings and scheduler.txt": {
        "channel_settings",
        "prompt_blocks",
        "topics",
        "channel_topics",
        "jobs",
    },
    "NewsShifter ERD 3 collection.txt": {
        "sources",
        "telegram_sources",
        "channel_sources",
        "source_topic_rubrics",
        "news_items",
        "news_seen",
    },
    "NewsShifter ERD 4 grouping.txt": {
        "grouped_news",
        "grouped_news_sources",
        "grouped_news_topics",
        "grouped_news_custom_topics",
        "custom_topics",
        "custom_topic_topics",
        "custom_topic_feedback",
        "event_history",
    },
    "NewsShifter ERD 5 drafts and publishing.txt": {
        "drafts",
        "draft_previews",
        "publications",
        "consumption_journal",
        "notification_log",
        "image_cache",
        "llm_usage",
    },
}


def _uml_entities(filename: str) -> list[str]:
    text_content = (UML_DIR / filename).read_text(encoding="utf-8")
    return re.findall(r'entity "([a-z_]+)', text_content)


def _uml_entity_columns(filename: str) -> dict[str, set[str]]:
    text_content = (UML_DIR / filename).read_text(encoding="utf-8")
    result: dict[str, set[str]] = {}
    pattern = r'entity "([a-z_]+)[^"]*" as [a-z_]+ \{(.*?)\n\}'
    for match in re.finditer(pattern, text_content, re.S):
        table, body = match.group(1), match.group(2)
        columns: set[str] = set()
        for line in body.splitlines():
            line = line.strip()
            if (
                not line
                or line.startswith("--")
                or line.startswith("..")
                or line.startswith("CHECK")
                or line.startswith("IX(")
                or line.startswith("UK(")
            ):
                continue
            column = re.match(r"^\*?\s*([a-z_]+)\s*:", line)
            if column:
                columns.add(column.group(1))
        result[table] = columns
    return result


def test_uml_erd_domains_match_models():
    all_tables: list[str] = []
    for filename, expected in UML_DOMAIN_ERDS.items():
        tables = _uml_entities(filename)
        assert len(tables) == len(set(tables)), filename
        assert set(tables) == expected, filename
        columns_by_table = _uml_entity_columns(filename)
        for table in tables:
            assert columns_by_table[table] == set(
                Base.metadata.tables[table].columns.keys()
            ), table
        all_tables.extend(tables)

    assert len(all_tables) == 31
    assert len(set(all_tables)) == 31
    assert set(all_tables) == EXPECTED_TABLES
    assert set(all_tables) == set(Base.metadata.tables)

    overview = _uml_entities("NewsShifter ERD 0 overview.txt")
    assert len(overview) == 31
    assert set(overview) == set(Base.metadata.tables)


@pytest.mark.asyncio
async def test_expected_tables_exist(engine):
    async with engine.connect() as conn:
        names = set(await conn.run_sync(lambda c: inspect(c).get_table_names()))
    missing = EXPECTED_TABLES - names
    assert not missing, f"missing tables: {sorted(missing)}"
    assert "grouped_news_" + "buffer" not in names


@pytest.mark.asyncio
async def test_channel_settings_has_no_drafts_limit_column(engine):
    async with engine.connect() as conn:
        columns = await conn.run_sync(
            lambda c: [
                column["name"]
                for column in inspect(c).get_columns("channel_settings")
            ]
        )
    assert "drafts_limit" not in columns


@pytest.mark.asyncio
async def test_custom_topics_has_template_code_column(engine):
    async with engine.connect() as conn:
        columns = await conn.run_sync(
            lambda c: [
                column["name"]
                for column in inspect(c).get_columns("custom_topics")
            ]
        )
    assert "template_code" in columns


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
                    "news_seen",
                    "grouped_news_sources",
                    "consumption_journal",
                    "event_history",
                    "custom_topics",
                    "custom_topic_topics",
                    "grouped_news_topics",
                    "custom_topic_feedback",
                    "grouped_news_custom_topics",
                    "source_topic_rubrics",
                    "image_cache",
                )
            }

        uniques = await conn.run_sync(collect)

    assert ("channel_id", "client_id") in uniques["channel_members"]
    assert ("draft_id", "client_id") in uniques["draft_previews"]
    assert ("channel_id", "grouped_news_id") in uniques["drafts"]
    assert any(cols == ("draft_id",) for cols in uniques["publications"])
    assert ("source_id", "external_id") in uniques["news_items"]
    assert ("source_id", "external_id") in uniques["news_seen"]
    assert ("grouped_news_id", "news_item_id") in uniques["grouped_news_sources"]
    assert (
        "channel_id",
        "grouped_news_id",
    ) in uniques["consumption_journal"]
    assert ("source_id", "rubric_code") in uniques["source_topic_rubrics"]
    assert ("url_hash",) in uniques["image_cache"]
    assert ("grouped_news_id",) in uniques["event_history"]
    assert ("custom_topic_id", "topic_id") in uniques["custom_topic_topics"]
    assert ("grouped_news_id", "topic_id") in uniques["grouped_news_topics"]
    assert (
        "grouped_news_id",
        "custom_topic_id",
    ) in uniques["grouped_news_custom_topics"]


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
        last_grouped_type = await conn.scalar(
            text(
                "SELECT DATA_TYPE FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_NAME = 'topics' "
                "AND COLUMN_NAME = 'last_grouped_at'"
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
        snippet_type = await conn.scalar(
            text(
                "SELECT DATA_TYPE FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_NAME = 'news_items' "
                "AND COLUMN_NAME = 'snippet'"
            )
        )
        source_links_type = await conn.scalar(
            text(
                "SELECT DATA_TYPE FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_NAME = 'drafts' "
                "AND COLUMN_NAME = 'source_links'"
            )
        )
        show_links_default = await conn.scalar(
            text(
                "SELECT COLUMN_DEFAULT FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_NAME = 'channel_settings' "
                "AND COLUMN_NAME = 'show_source_links'"
            )
        )

    assert body_type == "mediumtext"
    assert sleep_default == "0"
    assert last_grouped_type == "datetime"
    assert display_name_type == "varchar"
    assert snippet_type == "varchar"
    assert source_links_type == "json"
    assert show_links_default == "0"


@pytest.mark.asyncio
async def test_stage_three_columns(engine):
    async with engine.connect() as conn:
        channel_timezone_type = await conn.scalar(
            text(
                "SELECT DATA_TYPE FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_NAME = 'channels' "
                "AND COLUMN_NAME = 'timezone'"
            )
        )
        source_snippet_type = await conn.scalar(
            text(
                "SELECT DATA_TYPE FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_NAME = 'grouped_news_sources' "
                "AND COLUMN_NAME = 'snippet'"
            )
        )

    assert channel_timezone_type == "varchar"
    assert source_snippet_type == "varchar"


@pytest.mark.asyncio
async def test_stage_five_columns(engine):
    async with engine.connect() as conn:
        source_last_parsed_type = await conn.scalar(
            text(
                "SELECT DATA_TYPE FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_NAME = 'sources' "
                "AND COLUMN_NAME = 'last_parsed_at'"
            )
        )
        news_topic_nullable = await conn.scalar(
            text(
                "SELECT IS_NULLABLE FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_NAME = 'news_items' "
                "AND COLUMN_NAME = 'topic_id'"
            )
        )
        seen_topic_nullable = await conn.scalar(
            text(
                "SELECT IS_NULLABLE FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_NAME = 'news_seen' "
                "AND COLUMN_NAME = 'topic_id'"
            )
        )
        collect_interval = await conn.scalar(
            text(
                "SELECT COUNT(*) FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_NAME = 'channel_settings' "
                "AND COLUMN_NAME = 'collect_interval_' 'sec'"
            )
        )

    assert source_last_parsed_type == "datetime"
    assert news_topic_nullable == "YES"
    assert seen_topic_nullable == "YES"
    assert collect_interval == 0


@pytest.mark.asyncio
async def test_custom_topic_columns(engine):
    async with engine.connect() as conn:
        columns = {
            row[0]: row[1]
            for row in (
                await conn.execute(
                    text(
                        "SELECT COLUMN_NAME, DATA_TYPE "
                        "FROM information_schema.COLUMNS "
                        "WHERE TABLE_SCHEMA = DATABASE() "
                        "AND TABLE_NAME = 'custom_topics'"
                    )
                )
            ).all()
        }

    assert columns["scope_mode"] == "enum"
    assert columns["strictness"] == "enum"
    assert columns["status"] == "enum"
    assert columns["include_keywords"] == "json"
    assert columns["embedding"] == "json"


@pytest.mark.asyncio
async def test_consumption_journal_columns(engine):
    async with engine.connect() as conn:
        columns = {
            row[0]: row[1]
            for row in (
                await conn.execute(
                    text(
                        "SELECT COLUMN_NAME, DATA_TYPE "
                        "FROM information_schema.COLUMNS "
                        "WHERE TABLE_SCHEMA = DATABASE() "
                        "AND TABLE_NAME = 'consumption_journal'"
                    )
                )
            ).all()
        }
        fk_to_grouped = await conn.scalar(
            text(
                "SELECT COUNT(*) FROM information_schema.KEY_COLUMN_USAGE "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_NAME = 'consumption_journal' "
                "AND COLUMN_NAME = 'grouped_news_id' "
                "AND REFERENCED_TABLE_NAME IS NOT NULL"
            )
        )

    assert columns["anchor_key"] == "varchar"
    assert columns["kind"] == "enum"
    assert columns["consumed_at"] == "datetime"
    assert fk_to_grouped == 0


@pytest.mark.asyncio
async def test_llm_usage_columns(engine):
    async with engine.connect() as conn:
        columns = {
            row[0]: row[1]
            for row in (
                await conn.execute(
                    text(
                        "SELECT COLUMN_NAME, DATA_TYPE "
                        "FROM information_schema.COLUMNS "
                        "WHERE TABLE_SCHEMA = DATABASE() "
                        "AND TABLE_NAME = 'llm_usage'"
                    )
                )
            ).all()
        }
        fk_to_channel = await conn.scalar(
            text(
                "SELECT COUNT(*) FROM information_schema.KEY_COLUMN_USAGE "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_NAME = 'llm_usage' "
                "AND COLUMN_NAME = 'channel_id' "
                "AND REFERENCED_TABLE_NAME = 'channels'"
            )
        )

    assert columns["purpose"] == "varchar"
    assert columns["prompt_tokens"] == "int"
    assert columns["completion_tokens"] == "int"
    assert columns["total_tokens"] == "int"
    assert columns["created_at"] == "datetime"
    assert fk_to_channel == 1


@pytest.mark.asyncio
async def test_routing_decision_columns(engine):
    async with engine.connect() as conn:
        columns = {
            row[0]: (row[1], row[2])
            for row in (
                await conn.execute(
                    text(
                        "SELECT COLUMN_NAME, DATA_TYPE, COLUMN_TYPE "
                        "FROM information_schema.COLUMNS "
                        "WHERE TABLE_SCHEMA = DATABASE() "
                        "AND TABLE_NAME = 'grouped_news_custom_topics'"
                    )
                )
            ).all()
        }

    assert "verdict" not in columns
    assert columns["relevance"][0] == "enum"
    assert "exact" in columns["relevance"][1]
    assert "related" in columns["relevance"][1]
    assert columns["confidence"][0] == "enum"
    assert "high" in columns["confidence"][1]


@pytest.mark.asyncio
async def test_event_history_columns(engine):
    async with engine.connect() as conn:
        columns = {
            row[0]: row[1]
            for row in (
                await conn.execute(
                    text(
                        "SELECT COLUMN_NAME, DATA_TYPE "
                        "FROM information_schema.COLUMNS "
                        "WHERE TABLE_SCHEMA = DATABASE() "
                        "AND TABLE_NAME = 'event_history'"
                    )
                )
            ).all()
        }
        foreign_keys = await conn.scalar(
            text(
                "SELECT COUNT(*) FROM information_schema.KEY_COLUMN_USAGE "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_NAME = 'event_history' "
                "AND REFERENCED_TABLE_NAME IS NOT NULL"
            )
        )

    assert columns["grouped_news_id"] == "bigint"
    assert columns["anchor_key"] == "varchar"
    assert columns["embedding"] == "json"
    assert columns["expires_at"] == "datetime"
    assert foreign_keys == 0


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

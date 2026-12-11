"""Add source registry, Telegram sources and channel subscriptions.

Revision ID: e1f2a3b4c5d6
Revises: c4d5e6f7a8b9
Create Date: 2026-12-10
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "e1f2a3b4c5d6"
down_revision: Union[str, Sequence[str], None] = "c4d5e6f7a8b9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


BIGINT_UNSIGNED = sa.BigInteger().with_variant(
    mysql.BIGINT(unsigned=True),
    "mysql",
)
INTEGER_UNSIGNED = sa.Integer().with_variant(
    mysql.INTEGER(unsigned=True),
    "mysql",
)
SMALLINT_AS_TINYINT = sa.SmallInteger().with_variant(mysql.TINYINT(), "mysql")
DATETIME_3 = sa.DateTime().with_variant(mysql.DATETIME(fsp=3), "mysql")


def _fk_name(table: str, column: str, referenced_table: str) -> str | None:
    bind = op.get_bind()
    return bind.execute(
        sa.text(
            """
            SELECT CONSTRAINT_NAME
            FROM information_schema.KEY_COLUMN_USAGE
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = :table
              AND COLUMN_NAME = :column
              AND REFERENCED_TABLE_NAME = :referenced_table
            LIMIT 1
            """
        ),
        {
            "table": table,
            "column": column,
            "referenced_table": referenced_table,
        },
    ).scalar()


def _drop_source_fk(table: str, column: str = "source_id") -> None:
    name = _fk_name(table, column, "sources")
    if name:
        op.drop_constraint(name, table, type_="foreignkey")


def upgrade() -> None:
    _drop_source_fk("news_items")
    _drop_source_fk("news_seen")
    _drop_source_fk("source_topic_rubrics")
    _drop_source_fk("grouped_news_sources")

    op.execute(
        "ALTER TABLE sources MODIFY id INT UNSIGNED NOT NULL AUTO_INCREMENT"
    )
    op.execute(
        "ALTER TABLE news_items MODIFY source_id INT UNSIGNED NOT NULL"
    )
    op.execute(
        "ALTER TABLE news_seen MODIFY source_id INT UNSIGNED NOT NULL"
    )
    op.execute(
        "ALTER TABLE source_topic_rubrics "
        "MODIFY source_id INT UNSIGNED NOT NULL"
    )
    op.execute(
        "ALTER TABLE grouped_news_sources "
        "MODIFY source_id INT UNSIGNED NULL"
    )

    op.create_foreign_key(
        "news_items_ibfk_2",
        "news_items",
        "sources",
        ["source_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_news_seen_source_id_sources",
        "news_seen",
        "sources",
        ["source_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_source_topic_rubrics_source_id_sources",
        "source_topic_rubrics",
        "sources",
        ["source_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_grouped_news_sources_source_id_sources",
        "grouped_news_sources",
        "sources",
        ["source_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.add_column(
        "sources",
        sa.Column(
            "poll_interval_sec",
            INTEGER_UNSIGNED,
            server_default="120",
            nullable=False,
        ),
    )
    op.add_column(
        "sources",
        sa.Column("config", sa.JSON(), nullable=True),
    )

    op.execute(
        "ALTER TABLE sources "
        "MODIFY kind ENUM('site','telegram','web_api','tbd') NOT NULL"
    )
    op.execute(
        "UPDATE sources SET kind = 'site' WHERE kind = 'web_api'"
    )
    op.execute(
        "ALTER TABLE sources "
        "MODIFY kind ENUM('site','telegram','tbd') NOT NULL"
    )

    op.create_table(
        "telegram_sources",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column("source_id", INTEGER_UNSIGNED, nullable=False),
        sa.Column("tg_channel_id", sa.BigInteger(), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=True),
        sa.Column("last_message_id", sa.BigInteger(), nullable=True),
        sa.Column("last_parsed_at", DATETIME_3, nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "active",
                "paused",
                "error",
                "removed",
                name="telegram_source_status",
            ),
            server_default="active",
            nullable=False,
        ),
        sa.Column(
            "error_count",
            INTEGER_UNSIGNED,
            server_default="0",
            nullable=False,
        ),
        sa.Column("created_by_client_id", BIGINT_UNSIGNED, nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["sources.id"],
            name="fk_telegram_sources_source_id_sources",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_client_id"],
            ["clients.id"],
            name="fk_telegram_sources_created_by_client_id_clients",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "source_id",
            name="uq_telegram_sources_source_id",
        ),
        sa.UniqueConstraint(
            "tg_channel_id",
            name="uq_telegram_sources_tg_channel_id",
        ),
    )

    op.create_table(
        "channel_sources",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column("channel_id", BIGINT_UNSIGNED, nullable=False),
        sa.Column("source_id", INTEGER_UNSIGNED, nullable=False),
        sa.Column("added_by_client_id", BIGINT_UNSIGNED, nullable=True),
        sa.Column(
            "is_enabled",
            SMALLINT_AS_TINYINT,
            server_default="1",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.func.current_timestamp(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["channels.id"],
            name="fk_channel_sources_channel_id_channels",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["sources.id"],
            name="fk_channel_sources_source_id_sources",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["added_by_client_id"],
            ["clients.id"],
            name="fk_channel_sources_added_by_client_id_clients",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "channel_id",
            "source_id",
            name="uq_channel_sources_channel_source",
        ),
    )
    op.create_index(
        "ix_channel_sources_source_id",
        "channel_sources",
        ["source_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("channel_sources")
    op.drop_table("telegram_sources")

    _drop_source_fk("news_items")
    _drop_source_fk("news_seen")
    _drop_source_fk("source_topic_rubrics")
    _drop_source_fk("grouped_news_sources")

    op.execute(
        "ALTER TABLE news_items MODIFY source_id TINYINT UNSIGNED NOT NULL"
    )
    op.execute(
        "ALTER TABLE news_seen MODIFY source_id TINYINT UNSIGNED NOT NULL"
    )
    op.execute(
        "ALTER TABLE source_topic_rubrics "
        "MODIFY source_id TINYINT UNSIGNED NOT NULL"
    )
    op.execute(
        "ALTER TABLE grouped_news_sources "
        "MODIFY source_id TINYINT UNSIGNED NULL"
    )
    op.execute(
        "ALTER TABLE sources "
        "MODIFY id TINYINT UNSIGNED NOT NULL AUTO_INCREMENT"
    )

    op.create_foreign_key(
        "news_items_ibfk_2",
        "news_items",
        "sources",
        ["source_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_news_seen_source_id_sources",
        "news_seen",
        "sources",
        ["source_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_source_topic_rubrics_source_id_sources",
        "source_topic_rubrics",
        "sources",
        ["source_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_grouped_news_sources_source_id_sources",
        "grouped_news_sources",
        "sources",
        ["source_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.drop_column("sources", "config")
    op.drop_column("sources", "poll_interval_sec")

    op.execute(
        "ALTER TABLE sources "
        "MODIFY kind ENUM('site','telegram','web_api','tbd') NOT NULL"
    )
    op.execute(
        "UPDATE sources SET kind = 'web_api' WHERE kind = 'site'"
    )
    op.execute(
        "ALTER TABLE sources "
        "MODIFY kind ENUM('web_api','telegram','tbd') NOT NULL"
    )

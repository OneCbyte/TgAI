"""Switch analyses to grouped_news and grouped_news_sources.

Revision ID: 8c4d1e2f9a70
Revises: 7b2f4c9d1a60
Create Date: 2026-11-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "8c4d1e2f9a70"
down_revision: Union[str, Sequence[str], None] = "7b2f4c9d1a60"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


BIGINT_UNSIGNED = sa.BigInteger().with_variant(
    mysql.BIGINT(unsigned=True), "mysql"
)
TINYINT_UNSIGNED = sa.SmallInteger().with_variant(
    mysql.TINYINT(unsigned=True), "mysql"
)
TINYINT = sa.SmallInteger().with_variant(mysql.TINYINT(), "mysql")
DATETIME_3 = sa.DateTime().with_variant(mysql.DATETIME(fsp=3), "mysql")


def _create_old_news_opinions() -> None:
    op.create_table(
        "news_opinions",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column("analysis_id", BIGINT_UNSIGNED, nullable=False),
        sa.Column("news_item_id", BIGINT_UNSIGNED, nullable=True),
        sa.Column("source_id", TINYINT_UNSIGNED, nullable=True),
        sa.Column("source_name", sa.String(length=255), nullable=False),
        sa.Column("position", TINYINT_UNSIGNED, nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("text", mysql.MEDIUMTEXT(), nullable=False),
        sa.Column("created_at", DATETIME_3, nullable=False),
        sa.ForeignKeyConstraint(
            ["analysis_id"],
            ["news_analyses.id"],
            name="fk_news_opinions_analysis_id_news_analyses",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["news_item_id"],
            ["news_items.id"],
            name="fk_news_opinions_news_item_id_news_items",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["sources.id"],
            name="fk_news_opinions_source_id_sources",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "analysis_id",
            "position",
            name="uq_news_opinions_analysis_position",
        ),
    )
    op.create_index(
        "ix_news_opinions_analysis_id",
        "news_opinions",
        ["analysis_id"],
        unique=False,
    )
    op.create_index(
        "ix_news_opinions_news_item_id",
        "news_opinions",
        ["news_item_id"],
        unique=False,
    )
    op.create_index(
        "ix_news_opinions_source_id",
        "news_opinions",
        ["source_id"],
        unique=False,
    )


def upgrade() -> None:
    op.rename_table("news_analyses", "grouped_news")
    op.execute(
        "ALTER TABLE grouped_news "
        "RENAME INDEX ix_news_analyses_expires_at "
        "TO ix_grouped_news_expires_at"
    )
    op.execute(
        "ALTER TABLE grouped_news "
        "RENAME INDEX ix_news_analyses_topic_status_created_at "
        "TO ix_grouped_news_topic_status_created_at"
    )
    op.alter_column(
        "grouped_news",
        "summary",
        new_column_name="title",
        existing_type=sa.String(length=1024),
        existing_nullable=False,
    )
    op.drop_column("grouped_news", "facts")

    op.drop_table("news_opinions")

    op.alter_column(
        "news_items",
        "analysis_id",
        new_column_name="grouped_news_id",
        existing_type=BIGINT_UNSIGNED,
        existing_nullable=True,
    )
    op.execute(
        "ALTER TABLE news_items "
        "RENAME INDEX ix_news_items_analysis_id "
        "TO ix_news_items_grouped_news_id"
    )
    op.add_column(
        "news_items",
        sa.Column("snippet", sa.String(length=1000), nullable=True),
    )
    op.execute(
        "ALTER TABLE news_items "
        "MODIFY status ENUM('new','clustered','grouped','expired') NOT NULL"
    )
    op.execute(
        "UPDATE news_items SET status = 'grouped' WHERE status = 'clustered'"
    )
    op.execute(
        "ALTER TABLE news_items "
        "MODIFY status ENUM('new','grouped','expired') NOT NULL"
    )

    op.alter_column(
        "drafts",
        "analysis_id",
        new_column_name="grouped_news_id",
        existing_type=BIGINT_UNSIGNED,
        existing_nullable=True,
    )
    op.execute(
        "ALTER TABLE drafts "
        "RENAME INDEX ix_drafts_analysis_id "
        "TO ix_drafts_grouped_news_id"
    )
    op.execute(
        "ALTER TABLE drafts "
        "RENAME INDEX uq_drafts_channel_analysis "
        "TO uq_drafts_channel_grouped_news"
    )
    op.add_column(
        "drafts",
        sa.Column("source_links", sa.JSON(), nullable=True),
    )

    op.alter_column(
        "topics",
        "last_analyzed_at",
        new_column_name="last_grouped_at",
        existing_type=DATETIME_3,
        existing_nullable=True,
    )
    op.add_column(
        "channel_settings",
        sa.Column(
            "show_source_links",
            TINYINT,
            nullable=False,
            server_default="0",
        ),
    )

    op.create_table(
        "grouped_news_sources",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column("grouped_news_id", BIGINT_UNSIGNED, nullable=False),
        sa.Column("news_item_id", BIGINT_UNSIGNED, nullable=True),
        sa.Column("source_id", TINYINT_UNSIGNED, nullable=True),
        sa.Column("source_name", sa.String(length=255), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("body", mysql.MEDIUMTEXT(), nullable=True),
        sa.Column("url", sa.String(length=2048), nullable=True),
        sa.Column("published_at", DATETIME_3, nullable=True),
        sa.Column("position", TINYINT_UNSIGNED, nullable=False),
        sa.Column("created_at", DATETIME_3, nullable=False),
        sa.ForeignKeyConstraint(
            ["grouped_news_id"],
            ["grouped_news.id"],
            name="fk_grouped_news_sources_grouped_news_id_grouped_news",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["news_item_id"],
            ["news_items.id"],
            name="fk_grouped_news_sources_news_item_id_news_items",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["sources.id"],
            name="fk_grouped_news_sources_source_id_sources",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "grouped_news_id",
            "news_item_id",
            name="uq_grouped_news_sources_group_item",
        ),
    )
    op.create_index(
        "ix_grouped_news_sources_grouped_news_id",
        "grouped_news_sources",
        ["grouped_news_id"],
        unique=False,
    )
    op.create_index(
        "ix_grouped_news_sources_news_item_id",
        "grouped_news_sources",
        ["news_item_id"],
        unique=False,
    )
    op.create_index(
        "ix_grouped_news_sources_source_id",
        "grouped_news_sources",
        ["source_id"],
        unique=False,
    )

    op.execute(
        """
        INSERT INTO grouped_news_sources
            (grouped_news_id, news_item_id, source_id, source_name,
             title, body, url, published_at, position, created_at)
        SELECT
            ni.grouped_news_id,
            ni.id,
            ni.source_id,
            COALESCE(s.display_name, s.code),
            ni.title,
            ni.body,
            ni.url,
            ni.published_at,
            ROW_NUMBER() OVER (
                PARTITION BY ni.grouped_news_id ORDER BY ni.id
            ) - 1,
            COALESCE(ni.fetched_at, CURRENT_TIMESTAMP(3))
        FROM news_items AS ni
        JOIN sources AS s ON s.id = ni.source_id
        WHERE ni.grouped_news_id IS NOT NULL
        """
    )


def downgrade() -> None:
    op.drop_table("grouped_news_sources")

    op.drop_column("channel_settings", "show_source_links")
    op.alter_column(
        "topics",
        "last_grouped_at",
        new_column_name="last_analyzed_at",
        existing_type=DATETIME_3,
        existing_nullable=True,
    )

    op.drop_column("drafts", "source_links")
    op.execute(
        "ALTER TABLE drafts "
        "RENAME INDEX uq_drafts_channel_grouped_news "
        "TO uq_drafts_channel_analysis"
    )
    op.execute(
        "ALTER TABLE drafts "
        "RENAME INDEX ix_drafts_grouped_news_id "
        "TO ix_drafts_analysis_id"
    )
    op.alter_column(
        "drafts",
        "grouped_news_id",
        new_column_name="analysis_id",
        existing_type=BIGINT_UNSIGNED,
        existing_nullable=True,
    )

    op.execute(
        "ALTER TABLE news_items "
        "MODIFY status ENUM('new','clustered','grouped','expired') NOT NULL"
    )
    op.execute(
        "UPDATE news_items SET status = 'clustered' WHERE status = 'grouped'"
    )
    op.execute(
        "ALTER TABLE news_items "
        "MODIFY status ENUM('new','clustered','expired') NOT NULL"
    )
    op.drop_column("news_items", "snippet")
    op.execute(
        "ALTER TABLE news_items "
        "RENAME INDEX ix_news_items_grouped_news_id "
        "TO ix_news_items_analysis_id"
    )
    op.alter_column(
        "news_items",
        "grouped_news_id",
        new_column_name="analysis_id",
        existing_type=BIGINT_UNSIGNED,
        existing_nullable=True,
    )

    op.add_column(
        "grouped_news",
        sa.Column("facts", sa.JSON(), nullable=True),
    )
    op.alter_column(
        "grouped_news",
        "title",
        new_column_name="summary",
        existing_type=sa.String(length=1024),
        existing_nullable=False,
    )
    op.execute(
        "ALTER TABLE grouped_news "
        "RENAME INDEX ix_grouped_news_topic_status_created_at "
        "TO ix_news_analyses_topic_status_created_at"
    )
    op.execute(
        "ALTER TABLE grouped_news "
        "RENAME INDEX ix_grouped_news_expires_at "
        "TO ix_news_analyses_expires_at"
    )
    op.rename_table("grouped_news", "news_analyses")
    _create_old_news_opinions()

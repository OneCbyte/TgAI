"""Rename event clusters to news analyses and add opinions.

Revision ID: 7b2f4c9d1a60
Revises: 6e1f4a8b2c50
Create Date: 2026-11-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "7b2f4c9d1a60"
down_revision: Union[str, Sequence[str], None] = "6e1f4a8b2c50"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


BIGINT_UNSIGNED = sa.BigInteger().with_variant(
    mysql.BIGINT(unsigned=True), "mysql"
)
TINYINT_UNSIGNED = sa.SmallInteger().with_variant(
    mysql.TINYINT(unsigned=True), "mysql"
)
DATETIME_3 = sa.DateTime().with_variant(mysql.DATETIME(fsp=3), "mysql")


def upgrade() -> None:
    op.rename_table("event_clusters", "news_analyses")
    op.execute(
        "ALTER TABLE news_analyses "
        "RENAME INDEX ix_event_clusters_expires_at "
        "TO ix_news_analyses_expires_at"
    )
    op.execute(
        "ALTER TABLE news_analyses "
        "RENAME INDEX ix_event_clusters_topic_status_created_at "
        "TO ix_news_analyses_topic_status_created_at"
    )

    op.alter_column(
        "news_items",
        "cluster_id",
        new_column_name="analysis_id",
        existing_type=BIGINT_UNSIGNED,
        existing_nullable=True,
    )
    op.execute(
        "ALTER TABLE news_items "
        "RENAME INDEX ix_news_items_cluster_id "
        "TO ix_news_items_analysis_id"
    )

    op.alter_column(
        "drafts",
        "cluster_id",
        new_column_name="analysis_id",
        existing_type=BIGINT_UNSIGNED,
        existing_nullable=True,
    )
    op.execute(
        "ALTER TABLE drafts "
        "RENAME INDEX uq_drafts_channel_cluster "
        "TO uq_drafts_channel_analysis"
    )
    op.execute(
        "ALTER TABLE drafts "
        "RENAME INDEX cluster_id "
        "TO ix_drafts_analysis_id"
    )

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

    op.add_column(
        "topics",
        sa.Column("last_analyzed_at", DATETIME_3, nullable=True),
    )
    op.add_column(
        "channel_settings",
        sa.Column(
            "sleep_enabled",
            sa.SmallInteger().with_variant(mysql.TINYINT(), "mysql"),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "sources",
        sa.Column("display_name", sa.String(length=128), nullable=True),
    )

    op.alter_column(
        "news_items",
        "body",
        existing_type=sa.Text(),
        type_=mysql.MEDIUMTEXT(),
        existing_nullable=True,
    )

    op.execute(
        "UPDATE sources SET display_name = 'Lenta.ru' "
        "WHERE code = 'lenta' AND display_name IS NULL"
    )
    op.execute(
        "UPDATE sources SET display_name = 'Telegram-пресеты' "
        "WHERE code = 'tg_preset' AND display_name IS NULL"
    )
    op.execute(
        "UPDATE sources SET display_name = 'Источник TBD' "
        "WHERE code = 'news_tbd' AND display_name IS NULL"
    )


def downgrade() -> None:
    op.alter_column(
        "news_items",
        "body",
        existing_type=mysql.MEDIUMTEXT(),
        type_=sa.Text(),
        existing_nullable=True,
    )

    op.drop_column("sources", "display_name")
    op.drop_column("channel_settings", "sleep_enabled")
    op.drop_column("topics", "last_analyzed_at")

    op.drop_table("news_opinions")

    op.execute(
        "ALTER TABLE drafts "
        "RENAME INDEX ix_drafts_analysis_id "
        "TO cluster_id"
    )
    op.execute(
        "ALTER TABLE drafts "
        "RENAME INDEX uq_drafts_channel_analysis "
        "TO uq_drafts_channel_cluster"
    )
    op.alter_column(
        "drafts",
        "analysis_id",
        new_column_name="cluster_id",
        existing_type=BIGINT_UNSIGNED,
        existing_nullable=True,
    )

    op.execute(
        "ALTER TABLE news_items "
        "RENAME INDEX ix_news_items_analysis_id "
        "TO ix_news_items_cluster_id"
    )
    op.alter_column(
        "news_items",
        "analysis_id",
        new_column_name="cluster_id",
        existing_type=BIGINT_UNSIGNED,
        existing_nullable=True,
    )

    op.execute(
        "ALTER TABLE news_analyses "
        "RENAME INDEX ix_news_analyses_topic_status_created_at "
        "TO ix_event_clusters_topic_status_created_at"
    )
    op.execute(
        "ALTER TABLE news_analyses "
        "RENAME INDEX ix_news_analyses_expires_at "
        "TO ix_event_clusters_expires_at"
    )
    op.rename_table("news_analyses", "event_clusters")

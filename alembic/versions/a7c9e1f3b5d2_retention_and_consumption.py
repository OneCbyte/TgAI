"""Retention, grouped-news buffer and consumption ledger.

Revision ID: a7c9e1f3b5d2
Revises: f5b8c2d3a4e6
Create Date: 2026-12-01
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "a7c9e1f3b5d2"
down_revision: Union[str, Sequence[str], None] = "f5b8c2d3a4e6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


BIGINT_UNSIGNED = mysql.BIGINT(unsigned=True)
INTEGER_UNSIGNED = mysql.INTEGER(unsigned=True)
TINYINT_UNSIGNED = mysql.TINYINT(unsigned=True)
DATETIME_3 = mysql.DATETIME(fsp=3)
CHAR_64 = mysql.CHAR(64, collation="ascii_bin")


def _publications_draft_fk_name() -> str | None:
    bind = op.get_bind()
    return bind.execute(
        sa.text(
            """
            SELECT CONSTRAINT_NAME
            FROM information_schema.KEY_COLUMN_USAGE
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'publications'
              AND COLUMN_NAME = 'draft_id'
              AND REFERENCED_TABLE_NAME = 'drafts'
            LIMIT 1
            """
        )
    ).scalar()


def upgrade() -> None:
    op.add_column(
        "grouped_news_sources",
        sa.Column("image_urls", mysql.JSON(), nullable=True),
    )

    op.create_table(
        "news_seen",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column("source_id", TINYINT_UNSIGNED, nullable=False),
        sa.Column("external_id", sa.String(length=191), nullable=False),
        sa.Column("dedup_hash", CHAR_64, nullable=True),
        sa.Column("first_seen_at", DATETIME_3, nullable=False),
        sa.Column("last_seen_at", DATETIME_3, nullable=False),
        sa.Column("expires_at", DATETIME_3, nullable=False),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["sources.id"],
            name="fk_news_seen_source_id_sources",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_news_seen"),
        sa.UniqueConstraint(
            "source_id",
            "external_id",
            name="uq_news_seen_source_external_id",
        ),
    )
    op.create_index("ix_news_seen_expires_at", "news_seen", ["expires_at"])

    op.create_table(
        "grouped_news_buffer",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column("origin_grouped_news_id", BIGINT_UNSIGNED, nullable=True),
        sa.Column("topic_id", INTEGER_UNSIGNED, nullable=False),
        sa.Column("title", sa.String(length=1024), nullable=False),
        sa.Column("sources", mysql.JSON(), nullable=False),
        sa.Column("image_urls", mysql.JSON(), nullable=True),
        sa.Column("channel_ids", mysql.JSON(), nullable=False),
        sa.Column("channel_reasons", mysql.JSON(), nullable=True),
        sa.Column(
            "reason",
            sa.Enum(
                "sleep",
                "quiet_hours",
                "unprocessed",
                "mixed",
                name="grouped_news_buffer_reason",
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "buffered",
                "consumed",
                "expired",
                name="grouped_news_buffer_status",
            ),
            nullable=False,
        ),
        sa.Column("created_at", DATETIME_3, nullable=False),
        sa.Column("buffered_at", DATETIME_3, nullable=False),
        sa.Column("expires_at", DATETIME_3, nullable=False),
        sa.Column("consumed_at", DATETIME_3, nullable=True),
        sa.ForeignKeyConstraint(
            ["topic_id"],
            ["topics.id"],
            name="fk_grouped_news_buffer_topic_id_topics",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_grouped_news_buffer"),
        sa.UniqueConstraint(
            "origin_grouped_news_id",
            name="uq_grouped_news_buffer_origin_group",
        ),
    )
    op.create_index(
        "ix_grouped_news_buffer_status_expires_at",
        "grouped_news_buffer",
        ["status", "expires_at"],
    )
    op.create_index(
        "ix_grouped_news_buffer_topic_created_at",
        "grouped_news_buffer",
        ["topic_id", "created_at"],
    )

    op.create_table(
        "grouped_news_consumption",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column("channel_id", BIGINT_UNSIGNED, nullable=False),
        sa.Column("grouped_news_id", BIGINT_UNSIGNED, nullable=False),
        sa.Column("draft_id", BIGINT_UNSIGNED, nullable=True),
        sa.Column(
            "kind",
            sa.Enum(
                "draft",
                "digest",
                name="grouped_news_consumption_kind",
            ),
            nullable=False,
        ),
        sa.Column("consumed_at", DATETIME_3, nullable=False),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["channels.id"],
            name="fk_grouped_news_consumption_channel_id_channels",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["draft_id"],
            ["drafts.id"],
            name="fk_grouped_news_consumption_draft_id_drafts",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["grouped_news_id"],
            ["grouped_news.id"],
            name="fk_grouped_news_consumption_grouped_news_id_grouped_news",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_grouped_news_consumption"),
        sa.UniqueConstraint(
            "channel_id",
            "grouped_news_id",
            name="uq_grouped_news_consumption_channel_group",
        ),
    )
    op.create_index(
        "ix_grouped_news_consumption_channel_id",
        "grouped_news_consumption",
        ["channel_id"],
    )
    op.create_index(
        "ix_grouped_news_consumption_draft_id",
        "grouped_news_consumption",
        ["draft_id"],
    )
    op.create_index(
        "ix_grouped_news_consumption_grouped_news_id",
        "grouped_news_consumption",
        ["grouped_news_id"],
    )

    fk_name = _publications_draft_fk_name()
    if fk_name:
        op.drop_constraint(fk_name, "publications", type_="foreignkey")
    op.alter_column(
        "publications",
        "draft_id",
        existing_type=BIGINT_UNSIGNED,
        nullable=True,
    )
    op.create_foreign_key(
        "fk_publications_draft_id_drafts",
        "publications",
        "drafts",
        ["draft_id"],
        ["id"],
        ondelete="SET NULL",
    )

    bind = op.get_bind()
    bind.execute(
        sa.text(
            """
            INSERT IGNORE INTO news_seen
                (source_id, external_id, dedup_hash,
                 first_seen_at, last_seen_at, expires_at)
            SELECT source_id, external_id, dedup_hash,
                   fetched_at, fetched_at, expires_at
            FROM news_items
            """
        )
    )
    bind.execute(
        sa.text(
            """
            INSERT IGNORE INTO grouped_news_consumption
                (channel_id, grouped_news_id, draft_id, kind, consumed_at)
            SELECT channel_id, grouped_news_id, id, 'draft',
                   COALESCE(decided_at, updated_at, created_at)
            FROM drafts
            WHERE grouped_news_id IS NOT NULL
            """
        )
    )
    bind.execute(
        sa.text(
            """
            UPDATE grouped_news
            SET expires_at = DATE_ADD(created_at, INTERVAL 12 HOUR)
            """
        )
    )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            """
            UPDATE grouped_news
            SET expires_at = DATE_ADD(created_at, INTERVAL 48 HOUR)
            """
        )
    )
    bind.execute(sa.text("DELETE FROM publications WHERE draft_id IS NULL"))

    op.drop_constraint(
        "fk_publications_draft_id_drafts",
        "publications",
        type_="foreignkey",
    )
    op.alter_column(
        "publications",
        "draft_id",
        existing_type=BIGINT_UNSIGNED,
        nullable=False,
    )
    op.create_foreign_key(
        "fk_publications_draft_id_drafts_legacy",
        "publications",
        "drafts",
        ["draft_id"],
        ["id"],
    )

    op.drop_index(
        "ix_grouped_news_consumption_grouped_news_id",
        table_name="grouped_news_consumption",
    )
    op.drop_index(
        "ix_grouped_news_consumption_draft_id",
        table_name="grouped_news_consumption",
    )
    op.drop_index(
        "ix_grouped_news_consumption_channel_id",
        table_name="grouped_news_consumption",
    )
    op.drop_table("grouped_news_consumption")

    op.drop_index(
        "ix_grouped_news_buffer_topic_created_at",
        table_name="grouped_news_buffer",
    )
    op.drop_index(
        "ix_grouped_news_buffer_status_expires_at",
        table_name="grouped_news_buffer",
    )
    op.drop_table("grouped_news_buffer")

    op.drop_index("ix_news_seen_expires_at", table_name="news_seen")
    op.drop_table("news_seen")

    op.drop_column("grouped_news_sources", "image_urls")

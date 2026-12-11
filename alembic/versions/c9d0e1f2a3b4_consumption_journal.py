"""Replace grouped-news consumption with the durable journal.

Revision ID: c9d0e1f2a3b4
Revises: b7c8d9e0f1a2
Create Date: 2026-12-10
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "c9d0e1f2a3b4"
down_revision: Union[str, Sequence[str], None] = "b7c8d9e0f1a2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


BIGINT_UNSIGNED = sa.BigInteger().with_variant(
    mysql.BIGINT(unsigned=True),
    "mysql",
)
DATETIME_3 = sa.DateTime().with_variant(mysql.DATETIME(fsp=3), "mysql")


def upgrade() -> None:
    op.create_table(
        "consumption_journal",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column("channel_id", BIGINT_UNSIGNED, nullable=False),
        sa.Column("grouped_news_id", BIGINT_UNSIGNED, nullable=False),
        sa.Column("anchor_key", sa.String(length=255), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "draft",
                "auto",
                "skipped",
                name="consumption_journal_kind",
            ),
            nullable=False,
        ),
        sa.Column("consumed_at", DATETIME_3, nullable=False),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["channels.id"],
            name="fk_consumption_journal_channel_id_channels",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "channel_id",
            "grouped_news_id",
            name="uq_consumption_journal_channel_group",
        ),
    )
    op.create_index(
        "ix_consumption_journal_grouped_news_id",
        "consumption_journal",
        ["grouped_news_id"],
        unique=False,
    )
    op.create_index(
        "ix_consumption_journal_channel_id",
        "consumption_journal",
        ["channel_id"],
        unique=False,
    )
    op.create_index(
        "ix_consumption_journal_consumed_at",
        "consumption_journal",
        ["consumed_at"],
        unique=False,
    )

    op.execute(
        """
        INSERT IGNORE INTO consumption_journal
            (channel_id, grouped_news_id, anchor_key, kind, consumed_at)
        SELECT
            c.channel_id,
            c.grouped_news_id,
            COALESCE(eh.anchor_key, CONCAT('group:', c.grouped_news_id)),
            CASE c.kind WHEN 'digest' THEN 'draft' ELSE c.kind END,
            c.consumed_at
        FROM grouped_news_consumption AS c
        LEFT JOIN event_history AS eh
          ON eh.grouped_news_id = c.grouped_news_id
        """
    )
    op.drop_table("grouped_news_consumption")


def downgrade() -> None:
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
                "skipped",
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
        sa.PrimaryKeyConstraint("id"),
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
        unique=False,
    )
    op.create_index(
        "ix_grouped_news_consumption_draft_id",
        "grouped_news_consumption",
        ["draft_id"],
        unique=False,
    )
    op.create_index(
        "ix_grouped_news_consumption_grouped_news_id",
        "grouped_news_consumption",
        ["grouped_news_id"],
        unique=False,
    )
    op.execute(
        """
        INSERT IGNORE INTO grouped_news_consumption
            (channel_id, grouped_news_id, draft_id, kind, consumed_at)
        SELECT
            c.channel_id,
            c.grouped_news_id,
            NULL,
            CASE c.kind WHEN 'auto' THEN 'draft' ELSE c.kind END,
            c.consumed_at
        FROM consumption_journal AS c
        JOIN grouped_news AS g ON g.id = c.grouped_news_id
        """
    )
    op.drop_table("consumption_journal")

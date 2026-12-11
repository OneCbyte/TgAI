"""Stage 3: channel timezone, source snippet and grouped-news buffer removal.

Revision ID: c7d8e9f0a1b2
Revises: e1f2a3b4c5d6
Create Date: 2026-12-10
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "c7d8e9f0a1b2"
down_revision: Union[str, Sequence[str], None] = "e1f2a3b4c5d6"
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
DATETIME_3 = sa.DateTime().with_variant(mysql.DATETIME(fsp=3), "mysql")


def upgrade() -> None:
    op.add_column(
        "channels",
        sa.Column("timezone", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "grouped_news_sources",
        sa.Column("snippet", sa.String(length=1000), nullable=True),
    )
    op.drop_table("grouped_news_buffer")


def downgrade() -> None:
    op.create_table(
        "grouped_news_buffer",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column("origin_grouped_news_id", BIGINT_UNSIGNED, nullable=True),
        sa.Column("topic_id", INTEGER_UNSIGNED, nullable=False),
        sa.Column("title", sa.String(length=1024), nullable=False),
        sa.Column("sources", sa.JSON(), nullable=False),
        sa.Column("image_urls", sa.JSON(), nullable=True),
        sa.Column("channel_ids", sa.JSON(), nullable=False),
        sa.Column("channel_reasons", sa.JSON(), nullable=True),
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

    op.drop_column("grouped_news_sources", "snippet")
    op.drop_column("channels", "timezone")

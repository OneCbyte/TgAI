"""Add append-only event history for grouping events.

Revision ID: f6a7b8c9d0e1
Revises: b5c6d7e8f9a0
Create Date: 2026-12-10
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "f6a7b8c9d0e1"
down_revision: Union[str, Sequence[str], None] = "b5c6d7e8f9a0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


BIGINT_UNSIGNED = sa.BigInteger().with_variant(
    mysql.BIGINT(unsigned=True),
    "mysql",
)
DATETIME_3 = sa.DateTime().with_variant(mysql.DATETIME(fsp=3), "mysql")


def upgrade() -> None:
    op.create_table(
        "event_history",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column("grouped_news_id", BIGINT_UNSIGNED, nullable=False),
        sa.Column("anchor_key", sa.String(length=255), nullable=False),
        sa.Column("title", sa.String(length=1024), nullable=False),
        sa.Column("snippet", sa.String(length=1000), nullable=True),
        sa.Column("url", sa.String(length=2048), nullable=True),
        sa.Column(
            "origin",
            sa.Enum("grouping", name="event_history_origin"),
            server_default="grouping",
            nullable=False,
        ),
        sa.Column("embedding", sa.JSON(), nullable=True),
        sa.Column("embedding_model", sa.String(length=128), nullable=True),
        sa.Column("embedding_version", sa.String(length=32), nullable=True),
        sa.Column("embedded_at", DATETIME_3, nullable=True),
        sa.Column("created_at", DATETIME_3, nullable=False),
        sa.Column("expires_at", DATETIME_3, nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "grouped_news_id",
            name="uq_event_history_grouped_news_id",
        ),
    )
    op.create_index(
        "ix_event_history_expires_at",
        "event_history",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_event_history_anchor_key",
        "event_history",
        ["anchor_key"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_event_history_anchor_key", table_name="event_history")
    op.drop_index("ix_event_history_expires_at", table_name="event_history")
    op.drop_table("event_history")

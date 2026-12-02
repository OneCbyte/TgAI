"""Remove dead preset tables and legacy columns.

Revision ID: b3c4d5e6f7a8
Revises: a2b3c4d5e6f7
Create Date: 2026-12-03
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "b3c4d5e6f7a8"
down_revision: Union[str, Sequence[str], None] = "a2b3c4d5e6f7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_table("preset_channel_topics")
    op.drop_table("preset_channels")

    op.drop_column("clients", "language_code")
    op.drop_column("topics", "lenta_rubric")
    op.drop_column("jobs", "arq_job_id")
    op.drop_column("news_items", "tg_file_id")
    op.drop_column("drafts", "preview_message_id")
    op.drop_column("drafts", "scheduled_for")


def downgrade() -> None:
    op.add_column(
        "drafts",
        sa.Column(
            "scheduled_for",
            mysql.DATETIME(fsp=3),
            nullable=True,
        ),
    )
    op.add_column(
        "drafts",
        sa.Column("preview_message_id", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "news_items",
        sa.Column("tg_file_id", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "jobs",
        sa.Column("arq_job_id", sa.String(length=64), nullable=True),
    )
    op.create_unique_constraint(
        "uq_jobs_arq_job_id",
        "jobs",
        ["arq_job_id"],
    )
    op.add_column(
        "topics",
        sa.Column("lenta_rubric", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "clients",
        sa.Column(
            "language_code",
            sa.CHAR(length=2),
            server_default="ru",
            nullable=False,
        ),
    )

    op.create_table(
        "preset_channels",
        sa.Column(
            "id",
            sa.Integer().with_variant(
                mysql.INTEGER(unsigned=True),
                "mysql",
            ),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("tg_username", sa.String(length=64), nullable=False),
        sa.Column("tg_channel_id", sa.BigInteger(), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=True),
        sa.Column(
            "is_active",
            sa.SmallInteger().with_variant(mysql.TINYINT(), "mysql"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tg_channel_id"),
        sa.UniqueConstraint("tg_username"),
    )
    op.create_table(
        "preset_channel_topics",
        sa.Column(
            "preset_channel_id",
            sa.Integer().with_variant(
                mysql.INTEGER(unsigned=True),
                "mysql",
            ),
            nullable=False,
        ),
        sa.Column(
            "topic_id",
            sa.Integer().with_variant(
                mysql.INTEGER(unsigned=True),
                "mysql",
            ),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["preset_channel_id"], ["preset_channels.id"]),
        sa.ForeignKeyConstraint(["topic_id"], ["topics.id"]),
        sa.PrimaryKeyConstraint("preset_channel_id", "topic_id"),
    )
    op.create_index(
        "ix_preset_channel_topics_topic_id",
        "preset_channel_topics",
        ["topic_id"],
        unique=False,
    )

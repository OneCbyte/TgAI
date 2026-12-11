"""Add custom topics and broad event labels.

Revision ID: a1b2c3d4e5f6
Revises: f6a7b8c9d0e1
Create Date: 2026-12-10
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "a1b2c3d4e5f6"
down_revision: Union[str, Sequence[str], None] = "f6a7b8c9d0e1"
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
    op.create_table(
        "custom_topics",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column("channel_id", BIGINT_UNSIGNED, nullable=False),
        sa.Column("created_by_client_id", BIGINT_UNSIGNED, nullable=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column(
            "scope_mode",
            sa.Enum("all", "broad", name="custom_topic_scope"),
            nullable=False,
        ),
        sa.Column("include_keywords", sa.JSON(), nullable=True),
        sa.Column("synonyms", sa.JSON(), nullable=True),
        sa.Column("exclude_keywords", sa.JSON(), nullable=True),
        sa.Column(
            "strictness",
            sa.Enum(
                "wider",
                "norm",
                "narrower",
                name="custom_topic_strictness",
            ),
            server_default="norm",
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum("draft", "active", "paused", name="custom_topic_status"),
            server_default="draft",
            nullable=False,
        ),
        sa.Column(
            "version",
            sa.Integer(),
            server_default="1",
            nullable=False,
        ),
        sa.Column("embedding", sa.JSON(), nullable=True),
        sa.Column("embedding_model", sa.String(length=128), nullable=True),
        sa.Column("embedding_version", sa.String(length=32), nullable=True),
        sa.Column("embedded_at", DATETIME_3, nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["channels.id"],
            name="fk_custom_topics_channel_id_channels",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_client_id"],
            ["clients.id"],
            name="fk_custom_topics_created_by_client_id_clients",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_custom_topics_channel_status",
        "custom_topics",
        ["channel_id", "status"],
        unique=False,
    )

    op.create_table(
        "custom_topic_topics",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column("custom_topic_id", BIGINT_UNSIGNED, nullable=False),
        sa.Column("topic_id", INTEGER_UNSIGNED, nullable=False),
        sa.ForeignKeyConstraint(
            ["custom_topic_id"],
            ["custom_topics.id"],
            name="fk_custom_topic_topics_custom_topic_id_custom_topics",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["topic_id"],
            ["topics.id"],
            name="fk_custom_topic_topics_topic_id_topics",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "custom_topic_id",
            "topic_id",
            name="uq_custom_topic_topics_topic",
        ),
    )
    op.create_index(
        "ix_custom_topic_topics_topic_id",
        "custom_topic_topics",
        ["topic_id"],
        unique=False,
    )

    op.create_table(
        "grouped_news_topics",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column("grouped_news_id", BIGINT_UNSIGNED, nullable=False),
        sa.Column("topic_id", INTEGER_UNSIGNED, nullable=False),
        sa.Column(
            "method",
            sa.Enum(
                "inherited_from_site",
                name="grouped_news_topic_method",
            ),
            server_default="inherited_from_site",
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["grouped_news_id"],
            ["grouped_news.id"],
            name="fk_grouped_news_topics_grouped_news_id_grouped_news",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["topic_id"],
            ["topics.id"],
            name="fk_grouped_news_topics_topic_id_topics",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "grouped_news_id",
            "topic_id",
            name="uq_grouped_news_topics_topic",
        ),
    )
    op.create_index(
        "ix_grouped_news_topics_topic_id",
        "grouped_news_topics",
        ["topic_id"],
        unique=False,
    )

    op.create_table(
        "custom_topic_feedback",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column("custom_topic_id", BIGINT_UNSIGNED, nullable=False),
        sa.Column("grouped_news_id", BIGINT_UNSIGNED, nullable=True),
        sa.Column("draft_id", BIGINT_UNSIGNED, nullable=True),
        sa.Column(
            "label",
            sa.Enum(
                "relevant",
                "irrelevant",
                name="custom_topic_feedback_label",
            ),
            nullable=False,
        ),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("client_id", BIGINT_UNSIGNED, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.func.current_timestamp(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["custom_topic_id"],
            ["custom_topics.id"],
            name="fk_custom_topic_feedback_custom_topic_id_custom_topics",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["client_id"],
            ["clients.id"],
            name="fk_custom_topic_feedback_client_id_clients",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_custom_topic_feedback_topic_id",
        "custom_topic_feedback",
        ["custom_topic_id"],
        unique=False,
    )
    op.create_index(
        "ix_custom_topic_feedback_grouped_news_id",
        "custom_topic_feedback",
        ["grouped_news_id"],
        unique=False,
    )
    op.create_index(
        "ix_custom_topic_feedback_client_id",
        "custom_topic_feedback",
        ["client_id"],
        unique=False,
    )

    op.create_table(
        "grouped_news_custom_topics",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column("grouped_news_id", BIGINT_UNSIGNED, nullable=False),
        sa.Column("custom_topic_id", BIGINT_UNSIGNED, nullable=False),
        sa.Column(
            "verdict",
            sa.Enum(
                "relevant",
                "irrelevant",
                name="custom_topic_verdict",
            ),
            nullable=False,
        ),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("matcher", sa.String(length=32), nullable=True),
        sa.Column(
            "topic_version",
            sa.Integer(),
            server_default="1",
            nullable=False,
        ),
        sa.Column("matcher_version", sa.String(length=32), nullable=True),
        sa.Column("decided_at", DATETIME_3, nullable=True),
        sa.ForeignKeyConstraint(
            ["grouped_news_id"],
            ["grouped_news.id"],
            name="fk_grouped_news_custom_topics_grouped_news_id_grouped_news",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["custom_topic_id"],
            ["custom_topics.id"],
            name="fk_grouped_news_custom_topics_custom_topic_id_custom_topics",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "grouped_news_id",
            "custom_topic_id",
            name="uq_grouped_news_custom_topics_topic",
        ),
    )
    op.create_index(
        "ix_grouped_news_custom_topics_custom_topic_id",
        "grouped_news_custom_topics",
        ["custom_topic_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("grouped_news_custom_topics")
    op.drop_table("custom_topic_feedback")
    op.drop_table("grouped_news_topics")
    op.drop_table("custom_topic_topics")
    op.drop_table("custom_topics")

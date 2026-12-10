"""Stage 5: global news pool and source-based collection.

Revision ID: b5c6d7e8f9a0
Revises: c7d8e9f0a1b2
Create Date: 2026-12-10
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "b5c6d7e8f9a0"
down_revision: Union[str, Sequence[str], None] = "c7d8e9f0a1b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


INTEGER_UNSIGNED = sa.Integer().with_variant(
    mysql.INTEGER(unsigned=True),
    "mysql",
)
DATETIME_3 = sa.DateTime().with_variant(mysql.DATETIME(fsp=3), "mysql")


def _news_item_duplicates() -> int:
    bind = op.get_bind()
    return int(
        bind.execute(
            sa.text(
                """
                SELECT COUNT(*)
                FROM (
                    SELECT source_id, external_id
                    FROM news_items
                    GROUP BY source_id, external_id
                    HAVING COUNT(*) > 1
                ) AS duplicates
                """
            )
        ).scalar()
        or 0
    )


def upgrade() -> None:
    duplicates = _news_item_duplicates()
    if duplicates:
        raise RuntimeError(
            "news_items has duplicate (source_id, external_id) rows: "
            f"{duplicates}"
        )

    op.add_column(
        "sources",
        sa.Column("last_parsed_at", DATETIME_3, nullable=True),
    )

    op.create_unique_constraint(
        "uq_news_items_source_external",
        "news_items",
        ["source_id", "external_id"],
    )
    op.drop_constraint(
        "uq_news_items_source_external_topic",
        "news_items",
        type_="unique",
    )
    op.alter_column(
        "news_items",
        "topic_id",
        existing_type=INTEGER_UNSIGNED,
        nullable=True,
    )

    # news_seen is a 72-hour dedup cache, not content. Clearing it avoids
    # carrying per-topic duplicates into the global unique key.
    op.execute("DELETE FROM news_seen")
    op.create_unique_constraint(
        "uq_news_seen_source_external",
        "news_seen",
        ["source_id", "external_id"],
    )
    op.drop_constraint(
        "uq_news_seen_source_external_topic",
        "news_seen",
        type_="unique",
    )
    op.alter_column(
        "news_seen",
        "topic_id",
        existing_type=INTEGER_UNSIGNED,
        nullable=True,
    )

    op.drop_constraint(
        "ck_channel_settings_collect_interval_min",
        "channel_settings",
        type_="check",
    )
    op.drop_constraint(
        "ck_channel_settings_collect_interval_max",
        "channel_settings",
        type_="check",
    )
    op.drop_column("channel_settings", "collect_interval_sec")


def downgrade() -> None:
    op.add_column(
        "channel_settings",
        sa.Column(
            "collect_interval_sec",
            INTEGER_UNSIGNED,
            server_default="120",
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_channel_settings_collect_interval_min",
        "channel_settings",
        "collect_interval_sec >= 120",
    )
    op.create_check_constraint(
        "ck_channel_settings_collect_interval_max",
        "channel_settings",
        "collect_interval_sec <= 86400",
    )

    op.create_unique_constraint(
        "uq_news_seen_source_external_topic",
        "news_seen",
        ["source_id", "external_id", "topic_id"],
    )
    op.drop_constraint(
        "uq_news_seen_source_external",
        "news_seen",
        type_="unique",
    )

    op.create_unique_constraint(
        "uq_news_items_source_external_topic",
        "news_items",
        ["source_id", "external_id", "topic_id"],
    )
    op.drop_constraint(
        "uq_news_items_source_external",
        "news_items",
        type_="unique",
    )

    op.drop_column("sources", "last_parsed_at")

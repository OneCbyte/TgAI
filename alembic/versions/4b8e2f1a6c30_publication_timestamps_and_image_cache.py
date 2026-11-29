"""Add publication timestamps, image cache and publish_stale notification kind.

Revision ID: 4b8e2f1a6c30
Revises: 3a7d1c9e5b20
Create Date: 2026-11-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "4b8e2f1a6c30"
down_revision: Union[str, Sequence[str], None] = "3a7d1c9e5b20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


BIGINT_UNSIGNED = sa.BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql")


def upgrade() -> None:
    op.add_column(
        "publications",
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.add_column(
        "publications",
        sa.Column("updated_at", sa.DateTime(), nullable=True),
    )
    op.execute(
        "UPDATE publications SET "
        "created_at = COALESCE(published_at, CURRENT_TIMESTAMP), "
        "updated_at = COALESCE(published_at, CURRENT_TIMESTAMP)"
    )
    op.alter_column(
        "publications",
        "created_at",
        existing_type=sa.DateTime(),
        nullable=False,
    )
    op.alter_column(
        "publications",
        "updated_at",
        existing_type=sa.DateTime(),
        nullable=False,
    )

    op.create_table(
        "image_cache",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column(
            "url_hash",
            sa.CHAR(length=64).with_variant(
                mysql.CHAR(collation="ascii_bin", length=64), "mysql"
            ),
            nullable=False,
        ),
        sa.Column("url", sa.String(length=2048), nullable=False),
        sa.Column("tg_file_id", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_image_cache"),
        sa.UniqueConstraint("url_hash", name="uq_image_cache_url_hash"),
    )

    op.execute(
        "ALTER TABLE notification_log MODIFY COLUMN kind "
        "ENUM('rights_lost','bot_removed','channel_deleted','gen_failed',"
        "'reactivated','published','publish_stale') NOT NULL"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE notification_log SET kind = 'gen_failed' "
        "WHERE kind = 'publish_stale'"
    )
    op.execute(
        "ALTER TABLE notification_log MODIFY COLUMN kind "
        "ENUM('rights_lost','bot_removed','channel_deleted','gen_failed',"
        "'reactivated','published') NOT NULL"
    )

    op.drop_table("image_cache")

    op.drop_column("publications", "updated_at")
    op.drop_column("publications", "created_at")

"""Add per-channel generation batch size and lower the interval floor.

Revision ID: 9a7c2e4f1b30
Revises: 8c4d1e2f9a70
Create Date: 2026-11-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "9a7c2e4f1b30"
down_revision: Union[str, Sequence[str], None] = "8c4d1e2f9a70"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TINYINT_UNSIGNED = sa.SmallInteger().with_variant(
    mysql.TINYINT(unsigned=True), "mysql"
)


def upgrade() -> None:
    op.add_column(
        "channel_settings",
        sa.Column(
            "generate_batch_size",
            TINYINT_UNSIGNED,
            server_default="5",
            nullable=False,
        ),
    )
    op.execute(
        "ALTER TABLE channel_settings "
        "DROP CHECK ck_channel_settings_generate_interval_min"
    )
    op.execute(
        "ALTER TABLE channel_settings "
        "ADD CONSTRAINT ck_channel_settings_generate_interval_min "
        "CHECK (generate_interval_sec >= 120)"
    )
    op.execute(
        "ALTER TABLE channel_settings "
        "ADD CONSTRAINT ck_channel_settings_generate_batch_size "
        "CHECK (generate_batch_size BETWEEN 1 AND 10)"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE channel_settings "
        "DROP CHECK ck_channel_settings_generate_batch_size"
    )
    # Existing two-minute channels cannot satisfy the old >= 300 check.
    op.execute(
        "UPDATE channel_settings "
        "SET generate_interval_sec = 300 "
        "WHERE generate_interval_sec < 300"
    )
    op.execute(
        "ALTER TABLE channel_settings "
        "DROP CHECK ck_channel_settings_generate_interval_min"
    )
    op.execute(
        "ALTER TABLE channel_settings "
        "ADD CONSTRAINT ck_channel_settings_generate_interval_min "
        "CHECK (generate_interval_sec >= 300)"
    )
    op.drop_column("channel_settings", "generate_batch_size")

"""Add a 24-hour upper bound for the generation interval.

Revision ID: c3e5f7a9b1d2
Revises: b2f3a4c5d6e7
Create Date: 2026-11-30
"""
from typing import Sequence, Union

from alembic import op


revision: str = "c3e5f7a9b1d2"
down_revision: Union[str, Sequence[str], None] = "b2f3a4c5d6e7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "UPDATE channel_settings "
        "SET generate_interval_sec = 86400 "
        "WHERE generate_interval_sec > 86400"
    )
    op.execute(
        "ALTER TABLE channel_settings "
        "ADD CONSTRAINT ck_channel_settings_generate_interval_max "
        "CHECK (generate_interval_sec <= 86400)"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE channel_settings "
        "DROP CHECK ck_channel_settings_generate_interval_max"
    )

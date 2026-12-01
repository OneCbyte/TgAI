"""Unify collection interval limits with generation.

Revision ID: d4a7b1c2e3f4
Revises: c3e5f7a9b1d2
Create Date: 2026-12-01
"""
from typing import Sequence, Union

from alembic import op


revision: str = "d4a7b1c2e3f4"
down_revision: Union[str, Sequence[str], None] = "c3e5f7a9b1d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "UPDATE channel_settings "
        "SET collect_interval_sec = 120 "
        "WHERE collect_interval_sec < 120"
    )
    op.execute(
        "ALTER TABLE channel_settings "
        "DROP CHECK ck_channel_settings_collect_interval_min"
    )
    op.execute(
        "ALTER TABLE channel_settings "
        "ADD CONSTRAINT ck_channel_settings_collect_interval_min "
        "CHECK (collect_interval_sec >= 120)"
    )
    op.execute(
        "ALTER TABLE channel_settings "
        "ADD CONSTRAINT ck_channel_settings_collect_interval_max "
        "CHECK (collect_interval_sec <= 86400)"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE channel_settings "
        "DROP CHECK ck_channel_settings_collect_interval_max"
    )
    op.execute(
        "ALTER TABLE channel_settings "
        "DROP CHECK ck_channel_settings_collect_interval_min"
    )
    op.execute(
        "ALTER TABLE channel_settings "
        "ADD CONSTRAINT ck_channel_settings_collect_interval_min "
        "CHECK (collect_interval_sec >= 30)"
    )

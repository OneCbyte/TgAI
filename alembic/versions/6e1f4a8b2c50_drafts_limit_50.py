"""Raise the default pending drafts limit to 50.

Revision ID: 6e1f4a8b2c50
Revises: 5c9f3a2b7d41
Create Date: 2026-11-30
"""
from typing import Sequence, Union

from alembic import op


revision: str = "6e1f4a8b2c50"
down_revision: Union[str, Sequence[str], None] = "5c9f3a2b7d41"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "UPDATE channel_settings SET drafts_limit = 50 WHERE drafts_limit = 10"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE channel_settings SET drafts_limit = 10 WHERE drafts_limit = 50"
    )

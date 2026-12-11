"""Drop the per-channel pending drafts limit.

Revision ID: e4f5a6b7c8d9
Revises: d2e3f4a5b6c7
Create Date: 2026-12-11
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "e4f5a6b7c8d9"
down_revision: Union[str, Sequence[str], None] = "d2e3f4a5b6c7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_column("channel_settings", "drafts_limit")


def downgrade() -> None:
    op.add_column(
        "channel_settings",
        sa.Column(
            "drafts_limit",
            sa.SmallInteger().with_variant(
                mysql.TINYINT(unsigned=True),
                "mysql",
            ),
            server_default="50",
            nullable=False,
        ),
    )

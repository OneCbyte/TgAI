"""Add template_code to custom topics.

Revision ID: a9b8c7d6e5f4
Revises: e4f5a6b7c8d9
Create Date: 2026-12-11
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a9b8c7d6e5f4"
down_revision: Union[str, Sequence[str], None] = "e4f5a6b7c8d9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "custom_topics",
        sa.Column("template_code", sa.String(length=64), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("custom_topics", "template_code")

"""Support multiple images on news items and drafts.

Revision ID: 1f2a6b8c9d30
Revises: c4c2b9a1e7f0
Create Date: 2026-11-29
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "1f2a6b8c9d30"
down_revision: Union[str, Sequence[str], None] = (
    "c4c2b9a1e7f0",
    "d1e5c72a9b14",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("news_items", sa.Column("image_urls", sa.JSON(), nullable=True))
    op.add_column("drafts", sa.Column("image_urls", sa.JSON(), nullable=True))
    op.add_column("drafts", sa.Column("image_file_ids", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("drafts", "image_file_ids")
    op.drop_column("drafts", "image_urls")
    op.drop_column("news_items", "image_urls")

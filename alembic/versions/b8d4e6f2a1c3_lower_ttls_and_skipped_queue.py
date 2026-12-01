"""Lower grouped-news TTLs and add skipped queue consumption kind.

Revision ID: b8d4e6f2a1c3
Revises: a7c9e1f3b5d2
Create Date: 2026-12-01
"""
from typing import Sequence, Union

from alembic import op


revision: str = "b8d4e6f2a1c3"
down_revision: Union[str, Sequence[str], None] = "a7c9e1f3b5d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE grouped_news_consumption "
        "MODIFY kind ENUM('draft', 'digest', 'skipped') NOT NULL"
    )
    op.execute(
        "UPDATE grouped_news "
        "SET expires_at = DATE_ADD(created_at, INTERVAL 2 HOUR)"
    )
    op.execute(
        "UPDATE grouped_news_buffer "
        "SET expires_at = DATE_ADD(buffered_at, INTERVAL 6 HOUR)"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE grouped_news "
        "SET expires_at = DATE_ADD(created_at, INTERVAL 12 HOUR)"
    )
    op.execute(
        "UPDATE grouped_news_buffer "
        "SET expires_at = DATE_ADD(buffered_at, INTERVAL 24 HOUR)"
    )
    op.execute("DELETE FROM grouped_news_consumption WHERE kind = 'skipped'")
    op.execute(
        "ALTER TABLE grouped_news_consumption "
        "MODIFY kind ENUM('draft', 'digest') NOT NULL"
    )

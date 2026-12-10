"""Align routing decisions with the Stage 11 LLM contract.

Revision ID: b7c8d9e0f1a2
Revises: a1b2c3d4e5f6
Create Date: 2026-12-10
"""
from typing import Sequence, Union

from alembic import op


revision: str = "b7c8d9e0f1a2"
down_revision: Union[str, Sequence[str], None] = "a1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # The table is empty as of this stage; exact/related is the routing
    # contract consumed by the generator in Stage 12.
    op.execute(
        "ALTER TABLE grouped_news_custom_topics "
        "CHANGE verdict relevance ENUM('exact','related') NOT NULL"
    )
    op.execute(
        "ALTER TABLE grouped_news_custom_topics "
        "CHANGE confidence confidence ENUM('high','medium','low') NULL"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE grouped_news_custom_topics "
        "CHANGE relevance verdict ENUM('relevant','irrelevant') NOT NULL"
    )
    op.execute(
        "ALTER TABLE grouped_news_custom_topics "
        "CHANGE confidence confidence FLOAT NULL"
    )

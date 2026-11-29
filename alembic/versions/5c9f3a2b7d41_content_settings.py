"""Add per-channel content settings (length, style, emotion).

Revision ID: 5c9f3a2b7d41
Revises: 4b8e2f1a6c30
Create Date: 2026-11-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "5c9f3a2b7d41"
down_revision: Union[str, Sequence[str], None] = "4b8e2f1a6c30"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "channel_settings",
        sa.Column(
            "post_length",
            sa.Enum(
                "short",
                "medium",
                "long",
                "custom",
                name="post_length",
            ),
            server_default="medium",
            nullable=False,
        ),
    )
    op.add_column(
        "channel_settings",
        sa.Column("post_length_custom", sa.SmallInteger(), nullable=True),
    )
    op.add_column(
        "channel_settings",
        sa.Column(
            "post_style",
            sa.Enum(
                "news",
                "digest",
                "mixed",
                "custom",
                name="post_style",
            ),
            server_default="news",
            nullable=False,
        ),
    )
    op.add_column(
        "channel_settings",
        sa.Column("post_style_prompt", sa.Text(), nullable=True),
    )
    op.add_column(
        "channel_settings",
        sa.Column(
            "post_emotion",
            sa.Enum(
                "neutral",
                "aggressive",
                "melancholic",
                "cheerful",
                "custom",
                name="post_emotion",
            ),
            server_default="neutral",
            nullable=False,
        ),
    )
    op.add_column(
        "channel_settings",
        sa.Column("post_emotion_prompt", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("channel_settings", "post_emotion_prompt")
    op.drop_column("channel_settings", "post_emotion")
    op.drop_column("channel_settings", "post_style_prompt")
    op.drop_column("channel_settings", "post_style")
    op.drop_column("channel_settings", "post_length_custom")
    op.drop_column("channel_settings", "post_length")

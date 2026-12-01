"""Drop legacy style/emotion prompt fields.

Revision ID: f5b8c2d3a4e6
Revises: d4a7b1c2e3f4
Create Date: 2026-12-01
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f5b8c2d3a4e6"
down_revision: Union[str, Sequence[str], None] = "d4a7b1c2e3f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_column("channel_settings", "post_style_prompt")
    op.drop_column("channel_settings", "post_emotion_prompt")
    op.drop_column("channel_settings", "post_style")
    op.drop_column("channel_settings", "post_emotion")


def downgrade() -> None:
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

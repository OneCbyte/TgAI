"""Add current-channel preference and publication notifications.

Revision ID: b96a31f4c27d
Revises: a811996209ba
Create Date: 2026-12-01
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "b96a31f4c27d"
down_revision: Union[str, Sequence[str], None] = "a811996209ba"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "channel_settings",
        sa.Column(
            "notify_publications",
            sa.SmallInteger().with_variant(mysql.TINYINT(), "mysql"),
            server_default="1",
            nullable=False,
        ),
    )
    op.create_table(
        "client_preferences",
        sa.Column(
            "client_id",
            sa.BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql"),
            nullable=False,
        ),
        sa.Column(
            "active_channel_id",
            sa.BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql"),
            nullable=True,
        ),
        sa.ForeignKeyConstraint(
            ["active_channel_id"],
            ["channels.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["client_id"],
            ["clients.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("client_id"),
    )


def downgrade() -> None:
    op.drop_table("client_preferences")
    op.drop_column("channel_settings", "notify_publications")

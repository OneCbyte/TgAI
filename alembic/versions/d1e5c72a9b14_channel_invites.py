"""Add channel invites.

Revision ID: d1e5c72a9b14
Revises: c4c2b9a1e7f0
Create Date: 2026-11-29
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "d1e5c72a9b14"
down_revision: Union[str, Sequence[str], None] = "c4c2b9a1e7f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


BIGINT_UNSIGNED = sa.BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql")
DATETIME_3 = sa.DateTime().with_variant(mysql.DATETIME(fsp=3), "mysql")


def upgrade() -> None:
    op.create_table(
        "channel_invites",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column("channel_id", BIGINT_UNSIGNED, nullable=False),
        sa.Column("token", sa.String(length=64), nullable=False),
        sa.Column("created_by", BIGINT_UNSIGNED, nullable=False),
        sa.Column("expires_at", DATETIME_3, nullable=False),
        sa.Column("max_uses", sa.SmallInteger(), server_default="1", nullable=False),
        sa.Column("used_count", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("revoked_at", DATETIME_3, nullable=True),
        sa.ForeignKeyConstraint(
            ["channel_id"], ["channels.id"], ondelete="CASCADE",
            name="fk_channel_invites_channel_id_channels",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["clients.id"],
            name="fk_channel_invites_created_by_clients",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_channel_invites"),
        sa.UniqueConstraint("token", name="uq_channel_invites_token"),
    )


def downgrade() -> None:
    op.drop_table("channel_invites")

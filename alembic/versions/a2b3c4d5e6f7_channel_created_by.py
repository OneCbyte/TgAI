"""Store channel creator separately from channel ownership.

Revision ID: a2b3c4d5e6f7
Revises: f1a2b3c4d5e6
Create Date: 2026-12-03
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy.dialects import mysql


revision: str = "a2b3c4d5e6f7"
down_revision: Union[str, Sequence[str], None] = "f1a2b3c4d5e6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("channels_ibfk_1", "channels", type_="foreignkey")
    op.alter_column(
        "channels",
        "client_id",
        new_column_name="created_by_client_id",
        existing_type=mysql.BIGINT(unsigned=True),
        nullable=True,
    )
    op.drop_index("ix_channels_client_id", table_name="channels")
    op.create_index(
        "ix_channels_created_by_client_id",
        "channels",
        ["created_by_client_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_channels_created_by_client_id",
        "channels",
        "clients",
        ["created_by_client_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_channels_created_by_client_id",
        "channels",
        type_="foreignkey",
    )
    op.drop_index("ix_channels_created_by_client_id", table_name="channels")
    op.alter_column(
        "channels",
        "created_by_client_id",
        new_column_name="client_id",
        existing_type=mysql.BIGINT(unsigned=True),
        nullable=False,
    )
    op.create_index("ix_channels_client_id", "channels", ["client_id"], unique=False)
    op.create_foreign_key(
        "channels_ibfk_1",
        "channels",
        "clients",
        ["client_id"],
        ["id"],
        ondelete="CASCADE",
    )

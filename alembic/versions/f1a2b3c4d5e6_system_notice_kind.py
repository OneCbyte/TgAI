"""Add the system_notice notification kind for CLI broadcasts.

Revision ID: f1a2b3c4d5e6
Revises: e3a7c1b9d4f2
Create Date: 2026-12-01
"""
from typing import Sequence, Union

from alembic import op


revision: str = "f1a2b3c4d5e6"
down_revision: Union[str, Sequence[str], None] = "e3a7c1b9d4f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE notification_log MODIFY COLUMN kind "
        "ENUM('rights_lost','bot_removed','channel_deleted','gen_failed',"
        "'reactivated','published','publish_stale','system_notice') NOT NULL"
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM notification_log WHERE kind = 'system_notice'"
    )
    op.execute(
        "ALTER TABLE notification_log MODIFY COLUMN kind "
        "ENUM('rights_lost','bot_removed','channel_deleted','gen_failed',"
        "'reactivated','published','publish_stale') NOT NULL"
    )

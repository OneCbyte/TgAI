"""Stage 14: add minimal LLM usage journal.

Revision ID: d2e3f4a5b6c7
Revises: c9d0e1f2a3b4
Create Date: 2026-12-10
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "d2e3f4a5b6c7"
down_revision: Union[str, Sequence[str], None] = "c9d0e1f2a3b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


BIGINT_UNSIGNED = sa.BigInteger().with_variant(
    mysql.BIGINT(unsigned=True),
    "mysql",
)
INTEGER_UNSIGNED = sa.Integer().with_variant(
    mysql.INTEGER(unsigned=True),
    "mysql",
)
DATETIME_3 = sa.DateTime().with_variant(mysql.DATETIME(fsp=3), "mysql")


def upgrade() -> None:
    op.create_table(
        "llm_usage",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column("channel_id", BIGINT_UNSIGNED, nullable=True),
        sa.Column("purpose", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column(
            "prompt_tokens",
            INTEGER_UNSIGNED,
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "completion_tokens",
            INTEGER_UNSIGNED,
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "total_tokens",
            INTEGER_UNSIGNED,
            server_default="0",
            nullable=False,
        ),
        sa.Column("created_at", DATETIME_3, nullable=False),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["channels.id"],
            name="fk_llm_usage_channel_id_channels",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_llm_usage_channel_created",
        "llm_usage",
        ["channel_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_llm_usage_created_at",
        "llm_usage",
        ["created_at"],
        unique=False,
    )


def downgrade() -> None:
    # MySQL drops indexes and the FK together with the table.
    op.drop_table("llm_usage")

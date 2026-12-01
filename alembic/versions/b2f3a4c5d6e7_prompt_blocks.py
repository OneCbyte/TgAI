"""Add prompt blocks and channel prompt selections.

Revision ID: b2f3a4c5d6e7
Revises: 9a7c2e4f1b30
Create Date: 2026-11-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "b2f3a4c5d6e7"
down_revision: Union[str, Sequence[str], None] = "9a7c2e4f1b30"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


BIGINT_UNSIGNED = sa.BigInteger().with_variant(
    mysql.BIGINT(unsigned=True), "mysql"
)
TINYINT = sa.SmallInteger().with_variant(mysql.TINYINT(), "mysql")
DATETIME_3 = sa.DateTime().with_variant(mysql.DATETIME(fsp=3), "mysql")


def upgrade() -> None:
    op.create_table(
        "prompt_blocks",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "style",
                "persona",
                "emotion",
                name="prompt_block_kind",
            ),
            nullable=False,
        ),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=128), nullable=False),
        sa.Column("body", mysql.MEDIUMTEXT(), nullable=False),
        sa.Column("is_system", TINYINT, nullable=False, server_default="0"),
        sa.Column("channel_id", BIGINT_UNSIGNED, nullable=True),
        sa.Column("created_by_client_id", BIGINT_UNSIGNED, nullable=True),
        sa.Column("sort_order", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("is_active", TINYINT, nullable=False, server_default="1"),
        sa.Column(
            "created_at",
            DATETIME_3,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP(3)"),
        ),
        sa.Column(
            "updated_at",
            DATETIME_3,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP(3)"),
        ),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["channels.id"],
            name="fk_prompt_blocks_channel_id_channels",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_client_id"],
            ["clients.id"],
            name="fk_prompt_blocks_created_by_client_id_clients",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "kind",
            "code",
            name="uq_prompt_blocks_kind_code",
        ),
    )
    op.create_index(
        "ix_prompt_blocks_kind_channel_id",
        "prompt_blocks",
        ["kind", "channel_id"],
        unique=False,
    )
    op.create_index(
        "ix_prompt_blocks_kind_is_active",
        "prompt_blocks",
        ["kind", "is_active"],
        unique=False,
    )

    op.add_column(
        "channel_settings",
        sa.Column("style_block_id", BIGINT_UNSIGNED, nullable=True),
    )
    op.add_column(
        "channel_settings",
        sa.Column("persona_block_id", BIGINT_UNSIGNED, nullable=True),
    )
    op.add_column(
        "channel_settings",
        sa.Column("emotion_block_id", BIGINT_UNSIGNED, nullable=True),
    )
    op.create_foreign_key(
        "fk_channel_settings_style_block_id_prompt_blocks",
        "channel_settings",
        "prompt_blocks",
        ["style_block_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_channel_settings_persona_block_id_prompt_blocks",
        "channel_settings",
        "prompt_blocks",
        ["persona_block_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_channel_settings_emotion_block_id_prompt_blocks",
        "channel_settings",
        "prompt_blocks",
        ["emotion_block_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.add_column(
        "drafts",
        sa.Column("generation_meta", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("drafts", "generation_meta")

    op.drop_constraint(
        "fk_channel_settings_emotion_block_id_prompt_blocks",
        "channel_settings",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_channel_settings_persona_block_id_prompt_blocks",
        "channel_settings",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_channel_settings_style_block_id_prompt_blocks",
        "channel_settings",
        type_="foreignkey",
    )
    op.drop_column("channel_settings", "emotion_block_id")
    op.drop_column("channel_settings", "persona_block_id")
    op.drop_column("channel_settings", "style_block_id")

    op.drop_index("ix_prompt_blocks_kind_is_active", table_name="prompt_blocks")
    op.drop_index("ix_prompt_blocks_kind_channel_id", table_name="prompt_blocks")
    op.drop_table("prompt_blocks")

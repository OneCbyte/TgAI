"""Add channel membership and per-client draft previews.

Revision ID: c4c2b9a1e7f0
Revises: b96a31f4c27d
Create Date: 2026-11-29
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "c4c2b9a1e7f0"
down_revision: Union[str, Sequence[str], None] = "b96a31f4c27d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


BIGINT_UNSIGNED = sa.BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql")
SMALLINT_AS_TINYINT = sa.SmallInteger().with_variant(mysql.TINYINT(), "mysql")
DATETIME_3 = sa.DateTime().with_variant(mysql.DATETIME(fsp=3), "mysql")


def upgrade() -> None:
    op.add_column(
        "drafts",
        sa.Column("created_by_client_id", BIGINT_UNSIGNED, nullable=True),
    )
    op.add_column(
        "drafts",
        sa.Column("decided_by_client_id", BIGINT_UNSIGNED, nullable=True),
    )
    op.add_column(
        "drafts",
        sa.Column(
            "source",
            sa.Enum("generated", "manual", name="draft_source"),
            server_default="generated",
            nullable=False,
        ),
    )
    op.create_foreign_key(
        "fk_drafts_created_by_client_id_clients",
        "drafts",
        "clients",
        ["created_by_client_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_drafts_decided_by_client_id_clients",
        "drafts",
        "clients",
        ["decided_by_client_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_table(
        "channel_members",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column("channel_id", BIGINT_UNSIGNED, nullable=False),
        sa.Column("client_id", BIGINT_UNSIGNED, nullable=False),
        sa.Column(
            "role",
            sa.Enum("owner", "admin", name="channel_member_role"),
            server_default="admin",
            nullable=False,
        ),
        sa.Column(
            "notify_approvals",
            SMALLINT_AS_TINYINT,
            server_default="1",
            nullable=False,
        ),
        sa.Column(
            "notify_publications",
            SMALLINT_AS_TINYINT,
            server_default="1",
            nullable=False,
        ),
        sa.Column("invited_by", BIGINT_UNSIGNED, nullable=True),
        sa.Column(
            "created_at",
            DATETIME_3,
            server_default=sa.text("CURRENT_TIMESTAMP(3)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["channel_id"], ["channels.id"], ondelete="CASCADE",
            name="fk_channel_members_channel_id_channels",
        ),
        sa.ForeignKeyConstraint(
            ["client_id"], ["clients.id"], ondelete="CASCADE",
            name="fk_channel_members_client_id_clients",
        ),
        sa.ForeignKeyConstraint(
            ["invited_by"], ["clients.id"], ondelete="SET NULL",
            name="fk_channel_members_invited_by_clients",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_channel_members"),
        sa.UniqueConstraint(
            "channel_id", "client_id", name="uq_channel_members_channel_client"
        ),
    )
    op.create_index(
        "ix_channel_members_client_id", "channel_members", ["client_id"]
    )

    op.create_table(
        "draft_previews",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column("draft_id", BIGINT_UNSIGNED, nullable=False),
        sa.Column("client_id", BIGINT_UNSIGNED, nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("is_current", SMALLINT_AS_TINYINT, server_default="1", nullable=False),
        sa.ForeignKeyConstraint(
            ["draft_id"], ["drafts.id"], ondelete="CASCADE",
            name="fk_draft_previews_draft_id_drafts",
        ),
        sa.ForeignKeyConstraint(
            ["client_id"], ["clients.id"], ondelete="CASCADE",
            name="fk_draft_previews_client_id_clients",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_draft_previews"),
        sa.UniqueConstraint(
            "draft_id", "client_id", name="uq_draft_previews_draft_client"
        ),
    )

    connection = op.get_bind()
    connection.execute(
        sa.text(
            """INSERT INTO channel_members
                   (channel_id, client_id, role, notify_approvals,
                    notify_publications, invited_by, created_at)
               SELECT c.id, c.client_id, 'owner', 1,
                      COALESCE(cs.notify_publications, 1), NULL,
                      CURRENT_TIMESTAMP(3)
               FROM channels AS c
               LEFT JOIN channel_settings AS cs ON cs.channel_id = c.id"""
        )
    )
    connection.execute(
        sa.text(
            """INSERT INTO draft_previews
                   (draft_id, client_id, chat_id, message_id, is_current)
               SELECT d.id, c.client_id, cl.tg_chat_id,
                      d.preview_message_id, 1
               FROM drafts AS d
               JOIN channels AS c ON c.id = d.channel_id
               JOIN clients AS cl ON cl.id = c.client_id
               WHERE d.preview_message_id IS NOT NULL"""
        )
    )
    connection.execute(
        sa.text(
            "UPDATE drafts SET source = CASE "
            "WHEN cluster_id IS NULL THEN 'manual' ELSE 'generated' END"
        )
    )


def downgrade() -> None:
    op.drop_table("draft_previews")
    op.drop_index("ix_channel_members_client_id", table_name="channel_members")
    op.drop_table("channel_members")
    op.drop_constraint(
        "fk_drafts_decided_by_client_id_clients", "drafts", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_drafts_created_by_client_id_clients", "drafts", type_="foreignkey"
    )
    op.drop_column("drafts", "source")
    op.drop_column("drafts", "decided_by_client_id")
    op.drop_column("drafts", "created_by_client_id")

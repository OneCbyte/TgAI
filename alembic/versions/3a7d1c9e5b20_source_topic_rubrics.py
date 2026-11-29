"""Add cross-source topic rubric mapping.

Revision ID: 3a7d1c9e5b20
Revises: 1f2a6b8c9d30
Create Date: 2026-11-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "3a7d1c9e5b20"
down_revision: Union[str, Sequence[str], None] = "1f2a6b8c9d30"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


BIGINT_UNSIGNED = sa.BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql")
INTEGER_UNSIGNED = sa.Integer().with_variant(mysql.INTEGER(unsigned=True), "mysql")
SMALLINT_UNSIGNED_AS_TINYINT = sa.SmallInteger().with_variant(
    mysql.TINYINT(unsigned=True), "mysql"
)
SMALLINT_AS_TINYINT = sa.SmallInteger().with_variant(mysql.TINYINT(), "mysql")


def upgrade() -> None:
    op.create_table(
        "source_topic_rubrics",
        sa.Column("id", BIGINT_UNSIGNED, autoincrement=True, nullable=False),
        sa.Column("source_id", SMALLINT_UNSIGNED_AS_TINYINT, nullable=False),
        sa.Column("topic_id", INTEGER_UNSIGNED, nullable=False),
        sa.Column("rubric_code", sa.String(length=64), nullable=False),
        sa.Column(
            "is_active",
            SMALLINT_AS_TINYINT,
            server_default="1",
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["sources.id"],
            ondelete="CASCADE",
            name="fk_source_topic_rubrics_source_id_sources",
        ),
        sa.ForeignKeyConstraint(
            ["topic_id"],
            ["topics.id"],
            ondelete="CASCADE",
            name="fk_source_topic_rubrics_topic_id_topics",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_source_topic_rubrics"),
        sa.UniqueConstraint(
            "source_id",
            "rubric_code",
            name="uq_source_topic_rubrics_source_rubric",
        ),
    )
    op.create_index(
        "ix_source_topic_rubrics_topic_id",
        "source_topic_rubrics",
        ["topic_id"],
    )

    connection = op.get_bind()
    connection.execute(
        sa.text(
            """INSERT IGNORE INTO source_topic_rubrics
                   (source_id, topic_id, rubric_code, is_active, created_at, updated_at)
               SELECT s.id, t.id, t.lenta_rubric, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
               FROM topics AS t
               JOIN sources AS s ON s.code = 'lenta'
               WHERE t.lenta_rubric IS NOT NULL AND t.lenta_rubric <> ''"""
        )
    )


def downgrade() -> None:
    op.drop_table("source_topic_rubrics")

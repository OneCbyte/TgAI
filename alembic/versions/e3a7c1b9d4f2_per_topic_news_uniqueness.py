"""Make news deduplication topic-aware and normalize channel topics.

Revision ID: e3a7c1b9d4f2
Revises: b8d4e6f2a1c3
Create Date: 2026-12-01
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "e3a7c1b9d4f2"
down_revision: Union[str, Sequence[str], None] = "b8d4e6f2a1c3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


INTEGER_UNSIGNED = mysql.INTEGER(unsigned=True)


def upgrade() -> None:
    # The old unique index also backs the source_id foreign key.  Create the
    # replacement first so MySQL can switch the FK to it before the drop.
    op.create_unique_constraint(
        "uq_news_items_source_external_topic",
        "news_items",
        ["source_id", "external_id", "topic_id"],
    )
    op.drop_constraint(
        "uq_news_items_source_external_id",
        "news_items",
        type_="unique",
    )

    op.add_column(
        "news_seen",
        sa.Column("topic_id", INTEGER_UNSIGNED, nullable=True),
    )

    # Existing rows that still have a news_item get their topic from it.
    op.execute(
        """
        UPDATE news_seen ns
        JOIN news_items ni
          ON ni.source_id = ns.source_id
         AND ni.external_id = ns.external_id
        SET ns.topic_id = ni.topic_id
        WHERE ns.topic_id IS NULL
        """
    )

    # Same as news_items: create the replacement before dropping the old
    # unique index that currently supports the source_id foreign key.
    op.create_unique_constraint(
        "uq_news_seen_source_external_topic",
        "news_seen",
        ["source_id", "external_id", "topic_id"],
    )
    op.drop_constraint(
        "uq_news_seen_source_external_id",
        "news_seen",
        type_="unique",
    )

    # Orphans are rows for items that were already grouped/deleted.  Replicate
    # them to every active source->topic mapping so an old item cannot be
    # republished after the migration.
    op.execute(
        """
        CREATE TEMPORARY TABLE tmp_news_seen_orphans (
            source_id SMALLINT UNSIGNED NOT NULL,
            external_id VARCHAR(191) NOT NULL,
            dedup_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
            first_seen_at DATETIME(3) NOT NULL,
            last_seen_at DATETIME(3) NOT NULL,
            expires_at DATETIME(3) NOT NULL
        ) ENGINE=InnoDB
        """
    )
    op.execute(
        """
        INSERT INTO tmp_news_seen_orphans
            (source_id, external_id, dedup_hash,
             first_seen_at, last_seen_at, expires_at)
        SELECT source_id, external_id, dedup_hash,
               first_seen_at, last_seen_at, expires_at
        FROM news_seen
        WHERE topic_id IS NULL
        """
    )
    op.execute(
        """
        INSERT IGNORE INTO news_seen
            (source_id, external_id, dedup_hash,
             first_seen_at, last_seen_at, expires_at, topic_id)
        SELECT o.source_id, o.external_id, o.dedup_hash,
               o.first_seen_at, o.last_seen_at, o.expires_at,
               str.topic_id
        FROM tmp_news_seen_orphans o
        JOIN source_topic_rubrics str
          ON str.source_id = o.source_id
         AND str.is_active = 1
        """
    )
    op.execute("DROP TEMPORARY TABLE tmp_news_seen_orphans")
    op.execute("DELETE FROM news_seen WHERE topic_id IS NULL")

    op.alter_column(
        "news_seen",
        "topic_id",
        existing_type=INTEGER_UNSIGNED,
        nullable=False,
    )
    op.create_foreign_key(
        "fk_news_seen_topic_id_topics",
        "news_seen",
        "topics",
        ["topic_id"],
        ["id"],
        ondelete="CASCADE",
    )

    # A channel may only have either "all" or concrete topics.  Existing bad
    # rows keep "all" and lose the concrete topics.
    op.execute(
        """
        CREATE TEMPORARY TABLE tmp_all_channels (
            channel_id BIGINT UNSIGNED NOT NULL PRIMARY KEY
        ) ENGINE=InnoDB
        """
    )
    op.execute(
        """
        INSERT IGNORE INTO tmp_all_channels (channel_id)
        SELECT DISTINCT ct.channel_id
        FROM channel_topics ct
        JOIN topics t ON t.id = ct.topic_id
        WHERE t.code = 'all'
        """
    )
    op.execute(
        """
        DELETE ct
        FROM channel_topics ct
        JOIN tmp_all_channels tmp ON tmp.channel_id = ct.channel_id
        JOIN topics t ON t.id = ct.topic_id
        WHERE t.code <> 'all'
        """
    )
    op.execute("DROP TEMPORARY TABLE tmp_all_channels")

    # Normalize legacy alias topics that are still stored in channel_topics.
    op.execute(
        """
        INSERT IGNORE INTO channel_topics (channel_id, topic_id)
        SELECT ct.channel_id, canonical.id
        FROM channel_topics ct
        JOIN topics alias ON alias.id = ct.topic_id
        JOIN topics canonical ON canonical.code = CASE alias.code
            WHEN 'economy' THEN 'economics'
            WHEN 'tech' THEN 'science'
        END
        WHERE alias.code IN ('economy', 'tech')
        """
    )
    op.execute(
        """
        DELETE ct
        FROM channel_topics ct
        JOIN topics alias ON alias.id = ct.topic_id
        JOIN topics canonical ON canonical.code = CASE alias.code
            WHEN 'economy' THEN 'economics'
            WHEN 'tech' THEN 'science'
        END
        WHERE alias.code IN ('economy', 'tech')
        """
    )


def downgrade() -> None:
    # Data cleanup in channel_topics is intentionally irreversible: the old
    # alias/all rows are not reconstructed.
    op.drop_constraint(
        "fk_news_seen_topic_id_topics",
        "news_seen",
        type_="foreignkey",
    )
    op.execute(
        """
        DELETE n1
        FROM news_seen n1
        JOIN news_seen n2
          ON n1.source_id = n2.source_id
         AND n1.external_id = n2.external_id
         AND n1.id > n2.id
        """
    )
    op.create_unique_constraint(
        "uq_news_seen_source_external_id",
        "news_seen",
        ["source_id", "external_id"],
    )
    op.drop_constraint(
        "uq_news_seen_source_external_topic",
        "news_seen",
        type_="unique",
    )
    op.drop_column("news_seen", "topic_id")

    op.execute(
        """
        DELETE n1
        FROM news_items n1
        JOIN news_items n2
          ON n1.source_id = n2.source_id
         AND n1.external_id = n2.external_id
         AND n1.id > n2.id
        """
    )
    op.create_unique_constraint(
        "uq_news_items_source_external_id",
        "news_items",
        ["source_id", "external_id"],
    )
    op.drop_constraint(
        "uq_news_items_source_external_topic",
        "news_items",
        type_="unique",
    )

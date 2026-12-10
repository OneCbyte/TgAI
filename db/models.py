from datetime import datetime, time

from sqlalchemy import (
    BigInteger,
    CHAR,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    func,
    Index,
    Integer,
    JSON,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy.dialects.mysql import BIGINT as MySQLBigInteger
from sqlalchemy.dialects.mysql import CHAR as MySQLChar
from sqlalchemy.dialects.mysql import DATETIME as MySQLDateTime
from sqlalchemy.dialects.mysql import INTEGER as MySQLInteger
from sqlalchemy.dialects.mysql import MEDIUMTEXT as MySQLMediumText
from sqlalchemy.dialects.mysql import TINYINT as MySQLTinyInteger
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base, TimestampMixin


BIGINT_UNSIGNED = BigInteger().with_variant(
    MySQLBigInteger(unsigned=True), "mysql"
)
INTEGER_UNSIGNED = Integer().with_variant(
    MySQLInteger(unsigned=True), "mysql"
)
SMALLINT_AS_TINYINT = SmallInteger().with_variant(MySQLTinyInteger(), "mysql")
SMALLINT_UNSIGNED_AS_TINYINT = SmallInteger().with_variant(
    MySQLTinyInteger(unsigned=True), "mysql"
)
DATETIME_3 = DateTime(timezone=False).with_variant(
    MySQLDateTime(fsp=3), "mysql"
)
CHAR_64_ASCII_BIN = CHAR(64).with_variant(
    MySQLChar(64, collation="ascii_bin"), "mysql"
)
MEDIUMTEXT = Text().with_variant(MySQLMediumText(), "mysql")


class Client(TimestampMixin, Base):
    __tablename__ = "clients"

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    tg_user_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    tg_chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    first_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    timezone: Mapped[str] = mapped_column(
        String(64), default="Europe/Moscow", nullable=False
    )
    is_bot_blocked: Mapped[int] = mapped_column(
        SMALLINT_AS_TINYINT,
        default=0,
        nullable=False,
    )


class Channel(TimestampMixin, Base):
    __tablename__ = "channels"
    __table_args__ = (
        Index("ix_channels_created_by_client_id", "created_by_client_id"),
        Index("ix_channels_status", "status"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    created_by_client_id: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("clients.id", ondelete="SET NULL"),
        nullable=True,
    )
    tg_channel_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(
        Enum("active", "paused_no_rights", "removed", "deleted", name="channel_status"),
        nullable=False,
    )
    rights_checked_at: Mapped[datetime | None] = mapped_column(
        DATETIME_3,
        nullable=True,
    )
    posts_count: Mapped[int] = mapped_column(
        INTEGER_UNSIGNED,
        default=0,
        nullable=False,
    )


class ClientPreference(Base):
    __tablename__ = "client_preferences"

    client_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("clients.id", ondelete="CASCADE"),
        primary_key=True,
    )
    active_channel_id: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("channels.id", ondelete="SET NULL"),
        nullable=True,
    )


class ChannelMember(Base):
    __tablename__ = "channel_members"
    __table_args__ = (
        UniqueConstraint("channel_id", "client_id", name="uq_channel_members_channel_client"),
        Index("ix_channel_members_client_id", "client_id"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    channel_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("channels.id", ondelete="CASCADE"),
        nullable=False,
    )
    client_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("clients.id", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(
        Enum("owner", "admin", name="channel_member_role"),
        default="admin",
        server_default="admin",
        nullable=False,
    )
    notify_approvals: Mapped[int] = mapped_column(
        SMALLINT_AS_TINYINT,
        default=1,
        server_default="1",
        nullable=False,
    )
    notify_publications: Mapped[int] = mapped_column(
        SMALLINT_AS_TINYINT,
        default=1,
        server_default="1",
        nullable=False,
    )
    invited_by: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("clients.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME_3,
        server_default=func.current_timestamp(),
        nullable=False,
    )


class ChannelInvite(Base):
    __tablename__ = "channel_invites"
    __table_args__ = (
        UniqueConstraint("token", name="uq_channel_invites_token"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    channel_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("channels.id", ondelete="CASCADE"),
        nullable=False,
    )
    token: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("clients.id"),
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(DATETIME_3, nullable=False)
    max_uses: Mapped[int] = mapped_column(
        SmallInteger,
        default=1,
        server_default="1",
        nullable=False,
    )
    used_count: Mapped[int] = mapped_column(
        SmallInteger,
        default=0,
        server_default="0",
        nullable=False,
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DATETIME_3, nullable=True)


class PromptBlock(TimestampMixin, Base):
    __tablename__ = "prompt_blocks"
    __table_args__ = (
        UniqueConstraint("kind", "code", name="uq_prompt_blocks_kind_code"),
        Index("ix_prompt_blocks_kind_channel_id", "kind", "channel_id"),
        Index("ix_prompt_blocks_kind_is_active", "kind", "is_active"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    kind: Mapped[str] = mapped_column(
        Enum("style", "persona", "emotion", name="prompt_block_kind"),
        nullable=False,
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    body: Mapped[str] = mapped_column(MEDIUMTEXT, nullable=False)
    is_system: Mapped[int] = mapped_column(
        SMALLINT_AS_TINYINT,
        default=0,
        server_default="0",
        nullable=False,
    )
    channel_id: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("channels.id", ondelete="CASCADE"),
        nullable=True,
    )
    created_by_client_id: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("clients.id", ondelete="SET NULL"),
        nullable=True,
    )
    sort_order: Mapped[int] = mapped_column(
        SmallInteger,
        default=0,
        server_default="0",
        nullable=False,
    )
    version: Mapped[int] = mapped_column(
        Integer,
        default=1,
        server_default="1",
        nullable=False,
    )
    is_active: Mapped[int] = mapped_column(
        SMALLINT_AS_TINYINT,
        default=1,
        server_default="1",
        nullable=False,
    )


class ChannelSetting(TimestampMixin, Base):
    __tablename__ = "channel_settings"
    __table_args__ = (
        CheckConstraint(
            "generate_interval_sec >= 120",
            name="ck_channel_settings_generate_interval_min",
        ),
        CheckConstraint(
            "generate_interval_sec <= 86400",
            name="ck_channel_settings_generate_interval_max",
        ),
        CheckConstraint(
            "generate_batch_size BETWEEN 1 AND 10",
            name="ck_channel_settings_generate_batch_size",
        ),
        CheckConstraint(
            "(quiet_from IS NULL AND quiet_to IS NULL) "
            "OR (quiet_from IS NOT NULL AND quiet_to IS NOT NULL)",
            name="ck_channel_settings_quiet_pair",
        ),
    )

    channel_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("channels.id", ondelete="CASCADE"),
        primary_key=True,
    )
    mode: Mapped[str] = mapped_column(
        Enum("manual", "auto", name="channel_mode"),
        default="manual",
        nullable=False,
    )
    generate_interval_sec: Mapped[int] = mapped_column(
        INTEGER_UNSIGNED,
        default=900,
        nullable=False,
    )
    generate_batch_size: Mapped[int] = mapped_column(
        SMALLINT_UNSIGNED_AS_TINYINT,
        default=5,
        server_default="5",
        nullable=False,
    )
    quiet_enabled: Mapped[int] = mapped_column(
        SMALLINT_AS_TINYINT,
        default=0,
        nullable=False,
    )
    quiet_from: Mapped[time | None] = mapped_column(Time, nullable=True)
    quiet_to: Mapped[time | None] = mapped_column(Time, nullable=True)
    sleep_enabled: Mapped[int] = mapped_column(
        SMALLINT_AS_TINYINT,
        default=0,
        server_default="0",
        nullable=False,
    )
    show_source_links: Mapped[int] = mapped_column(
        SMALLINT_AS_TINYINT,
        default=0,
        server_default="0",
        nullable=False,
    )
    style_block_id: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("prompt_blocks.id", ondelete="SET NULL"),
        nullable=True,
    )
    persona_block_id: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("prompt_blocks.id", ondelete="SET NULL"),
        nullable=True,
    )
    emotion_block_id: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("prompt_blocks.id", ondelete="SET NULL"),
        nullable=True,
    )
    drafts_limit: Mapped[int] = mapped_column(
        SMALLINT_UNSIGNED_AS_TINYINT,
        default=50,
        nullable=False,
    )
    notify_publications: Mapped[int] = mapped_column(
        SMALLINT_AS_TINYINT,
        default=1,
        server_default="1",
        nullable=False,
    )
    post_length: Mapped[str] = mapped_column(
        Enum("short", "medium", "long", "custom", name="post_length"),
        default="medium",
        server_default="medium",
        nullable=False,
    )
    post_length_custom: Mapped[int | None] = mapped_column(
        SmallInteger,
        nullable=True,
    )



class Topic(Base):
    __tablename__ = "topics"

    id: Mapped[int] = mapped_column(
        INTEGER_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name_ru: Mapped[str] = mapped_column(String(128), nullable=False)
    section: Mapped[str] = mapped_column(
        Enum("news", name="topic_section"),
        default="news",
        nullable=False,
    )
    sort_order: Mapped[int] = mapped_column(SmallInteger, default=0, nullable=False)
    is_active: Mapped[int] = mapped_column(
        SMALLINT_AS_TINYINT,
        default=1,
        nullable=False,
    )
    last_collected_at: Mapped[datetime | None] = mapped_column(
        DATETIME_3,
        nullable=True,
    )
    last_grouped_at: Mapped[datetime | None] = mapped_column(
        DATETIME_3,
        nullable=True,
    )


class ChannelTopic(Base):
    __tablename__ = "channel_topics"
    __table_args__ = (Index("ix_channel_topics_topic_id", "topic_id"),)

    channel_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("channels.id", ondelete="CASCADE"),
        primary_key=True,
    )
    topic_id: Mapped[int] = mapped_column(
        INTEGER_UNSIGNED,
        ForeignKey("topics.id"),
        primary_key=True,
    )


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(
        INTEGER_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    kind: Mapped[str] = mapped_column(
        Enum("site", "telegram", "tbd", name="source_kind"),
        nullable=False,
    )
    poll_interval_sec: Mapped[int] = mapped_column(
        INTEGER_UNSIGNED,
        default=120,
        server_default="120",
        nullable=False,
    )
    config: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    last_parsed_at: Mapped[datetime | None] = mapped_column(
        DATETIME_3,
        nullable=True,
    )
    is_enabled: Mapped[int] = mapped_column(
        SMALLINT_AS_TINYINT,
        default=1,
        nullable=False,
    )


class TelegramSource(TimestampMixin, Base):
    __tablename__ = "telegram_sources"
    __table_args__ = (
        UniqueConstraint(
            "source_id",
            name="uq_telegram_sources_source_id",
        ),
        UniqueConstraint(
            "tg_channel_id",
            name="uq_telegram_sources_tg_channel_id",
        ),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    source_id: Mapped[int] = mapped_column(
        INTEGER_UNSIGNED,
        ForeignKey("sources.id", ondelete="CASCADE"),
        nullable=False,
    )
    tg_channel_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_message_id: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )
    last_parsed_at: Mapped[datetime | None] = mapped_column(
        DATETIME_3,
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        Enum(
            "active",
            "paused",
            "error",
            "removed",
            name="telegram_source_status",
        ),
        default="active",
        server_default="active",
        nullable=False,
    )
    error_count: Mapped[int] = mapped_column(
        INTEGER_UNSIGNED,
        default=0,
        server_default="0",
        nullable=False,
    )
    created_by_client_id: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("clients.id", ondelete="SET NULL"),
        nullable=True,
    )


class ChannelSource(Base):
    __tablename__ = "channel_sources"
    __table_args__ = (
        UniqueConstraint(
            "channel_id",
            "source_id",
            name="uq_channel_sources_channel_source",
        ),
        Index("ix_channel_sources_source_id", "source_id"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    channel_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("channels.id", ondelete="CASCADE"),
        nullable=False,
    )
    source_id: Mapped[int] = mapped_column(
        INTEGER_UNSIGNED,
        ForeignKey("sources.id", ondelete="CASCADE"),
        nullable=False,
    )
    added_by_client_id: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("clients.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_enabled: Mapped[int] = mapped_column(
        SMALLINT_AS_TINYINT,
        default=1,
        server_default="1",
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.current_timestamp(),
        nullable=False,
    )


class SourceTopicRubric(TimestampMixin, Base):
    __tablename__ = "source_topic_rubrics"
    __table_args__ = (
        UniqueConstraint(
            "source_id",
            "rubric_code",
            name="uq_source_topic_rubrics_source_rubric",
        ),
        Index("ix_source_topic_rubrics_topic_id", "topic_id"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    source_id: Mapped[int] = mapped_column(
        INTEGER_UNSIGNED,
        ForeignKey("sources.id", ondelete="CASCADE"),
        nullable=False,
    )
    topic_id: Mapped[int] = mapped_column(
        INTEGER_UNSIGNED,
        ForeignKey("topics.id", ondelete="CASCADE"),
        nullable=False,
    )
    rubric_code: Mapped[str] = mapped_column(String(64), nullable=False)
    is_active: Mapped[int] = mapped_column(
        SMALLINT_AS_TINYINT,
        default=1,
        server_default="1",
        nullable=False,
    )


class Job(TimestampMixin, Base):
    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_status_next_run_at", "status", "next_run_at"),)

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    channel_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("channels.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        Enum("scheduled", "running", "paused", "error", name="job_status"),
        nullable=False,
    )
    next_run_at: Mapped[datetime | None] = mapped_column(DATETIME_3, nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DATETIME_3, nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(
        SMALLINT_UNSIGNED_AS_TINYINT,
        default=0,
        nullable=False,
    )
    last_error: Mapped[str | None] = mapped_column(String(512), nullable=True)
    error_notified_at: Mapped[datetime | None] = mapped_column(
        DATETIME_3,
        nullable=True,
    )


class NewsItem(Base):
    __tablename__ = "news_items"
    __table_args__ = (
        UniqueConstraint(
            "source_id",
            "external_id",
            name="uq_news_items_source_external",
        ),
        Index(
            "ix_news_items_topic_status_published_at",
            "topic_id",
            "status",
            "published_at",
        ),
        Index("ix_news_items_grouped_news_id", "grouped_news_id"),
        Index("ix_news_items_expires_at", "expires_at"),
        Index("ix_news_items_dedup_hash", "dedup_hash"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    source_id: Mapped[int] = mapped_column(
        INTEGER_UNSIGNED,
        ForeignKey("sources.id"),
        nullable=False,
    )
    topic_id: Mapped[int | None] = mapped_column(
        INTEGER_UNSIGNED,
        ForeignKey("topics.id"),
        nullable=True,
    )
    external_id: Mapped[str] = mapped_column(String(191), nullable=False)
    dedup_hash: Mapped[str | None] = mapped_column(CHAR_64_ASCII_BIN, nullable=True)
    url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    snippet: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    body: Mapped[str | None] = mapped_column(MEDIUMTEXT, nullable=True)
    image_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    image_urls: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DATETIME_3, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DATETIME_3, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DATETIME_3, nullable=False)
    status: Mapped[str] = mapped_column(
        Enum("new", "grouped", "expired", name="news_item_status"),
        nullable=False,
    )
    grouped_news_id: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("grouped_news.id", ondelete="SET NULL"),
        nullable=True,
    )


class NewsSeen(Base):
    __tablename__ = "news_seen"
    __table_args__ = (
        UniqueConstraint(
            "source_id",
            "external_id",
            name="uq_news_seen_source_external",
        ),
        Index("ix_news_seen_expires_at", "expires_at"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    source_id: Mapped[int] = mapped_column(
        INTEGER_UNSIGNED,
        ForeignKey("sources.id"),
        nullable=False,
    )
    topic_id: Mapped[int | None] = mapped_column(
        INTEGER_UNSIGNED,
        ForeignKey("topics.id", ondelete="CASCADE"),
        nullable=True,
    )
    external_id: Mapped[str] = mapped_column(String(191), nullable=False)
    dedup_hash: Mapped[str | None] = mapped_column(CHAR_64_ASCII_BIN, nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DATETIME_3, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DATETIME_3, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DATETIME_3, nullable=False)


class ImageCache(TimestampMixin, Base):
    __tablename__ = "image_cache"
    __table_args__ = (
        UniqueConstraint("url_hash", name="uq_image_cache_url_hash"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    url_hash: Mapped[str] = mapped_column(CHAR_64_ASCII_BIN, nullable=False)
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    tg_file_id: Mapped[str] = mapped_column(String(128), nullable=False)


class GroupedNews(Base):
    __tablename__ = "grouped_news"
    __table_args__ = (
        Index(
            "ix_grouped_news_topic_status_created_at",
            "topic_id",
            "status",
            "created_at",
        ),
        Index("ix_grouped_news_expires_at", "expires_at"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    topic_id: Mapped[int] = mapped_column(
        INTEGER_UNSIGNED,
        ForeignKey("topics.id"),
        nullable=False,
    )
    fingerprint: Mapped[str] = mapped_column(
        CHAR_64_ASCII_BIN,
        unique=True,
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(1024), nullable=False)
    status: Mapped[str] = mapped_column(
        Enum("fresh", "expired", name="grouped_news_status"),
        default="fresh",
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(DATETIME_3, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DATETIME_3, nullable=False)


class GroupedNewsSource(Base):
    __tablename__ = "grouped_news_sources"
    __table_args__ = (
        UniqueConstraint(
            "grouped_news_id",
            "news_item_id",
            name="uq_grouped_news_sources_group_item",
        ),
        Index("ix_grouped_news_sources_grouped_news_id", "grouped_news_id"),
        Index("ix_grouped_news_sources_news_item_id", "news_item_id"),
        Index("ix_grouped_news_sources_source_id", "source_id"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    grouped_news_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("grouped_news.id", ondelete="CASCADE"),
        nullable=False,
    )
    news_item_id: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("news_items.id", ondelete="SET NULL"),
        nullable=True,
    )
    source_id: Mapped[int | None] = mapped_column(
        INTEGER_UNSIGNED,
        ForeignKey("sources.id", ondelete="SET NULL"),
        nullable=True,
    )
    source_name: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    body: Mapped[str | None] = mapped_column(MEDIUMTEXT, nullable=True)
    snippet: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    image_urls: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DATETIME_3, nullable=True)
    position: Mapped[int] = mapped_column(
        SMALLINT_UNSIGNED_AS_TINYINT,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(DATETIME_3, nullable=False)


class CustomTopic(TimestampMixin, Base):
    __tablename__ = "custom_topics"
    __table_args__ = (
        Index("ix_custom_topics_channel_status", "channel_id", "status"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    channel_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("channels.id", ondelete="CASCADE"),
        nullable=False,
    )
    created_by_client_id: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("clients.id", ondelete="SET NULL"),
        nullable=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    scope_mode: Mapped[str] = mapped_column(
        Enum("all", "broad", name="custom_topic_scope"),
        nullable=False,
    )
    include_keywords: Mapped[list | None] = mapped_column(JSON, nullable=True)
    synonyms: Mapped[list | None] = mapped_column(JSON, nullable=True)
    exclude_keywords: Mapped[list | None] = mapped_column(JSON, nullable=True)
    strictness: Mapped[str] = mapped_column(
        Enum("wider", "norm", "narrower", name="custom_topic_strictness"),
        default="norm",
        server_default="norm",
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        Enum("draft", "active", "paused", name="custom_topic_status"),
        default="draft",
        server_default="draft",
        nullable=False,
    )
    version: Mapped[int] = mapped_column(
        Integer,
        default=1,
        server_default="1",
        nullable=False,
    )
    # Reserved for the next iteration; never populated in this stage.
    embedding: Mapped[list[float] | None] = mapped_column(JSON, nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    embedding_version: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )
    embedded_at: Mapped[datetime | None] = mapped_column(
        DATETIME_3,
        nullable=True,
    )


class CustomTopicTopic(Base):
    __tablename__ = "custom_topic_topics"
    __table_args__ = (
        UniqueConstraint(
            "custom_topic_id",
            "topic_id",
            name="uq_custom_topic_topics_topic",
        ),
        Index("ix_custom_topic_topics_topic_id", "topic_id"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    custom_topic_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("custom_topics.id", ondelete="CASCADE"),
        nullable=False,
    )
    topic_id: Mapped[int] = mapped_column(
        INTEGER_UNSIGNED,
        ForeignKey("topics.id", ondelete="CASCADE"),
        nullable=False,
    )


class GroupedNewsTopic(Base):
    __tablename__ = "grouped_news_topics"
    __table_args__ = (
        UniqueConstraint(
            "grouped_news_id",
            "topic_id",
            name="uq_grouped_news_topics_topic",
        ),
        Index("ix_grouped_news_topics_topic_id", "topic_id"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    grouped_news_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("grouped_news.id", ondelete="CASCADE"),
        nullable=False,
    )
    topic_id: Mapped[int] = mapped_column(
        INTEGER_UNSIGNED,
        ForeignKey("topics.id", ondelete="CASCADE"),
        nullable=False,
    )
    method: Mapped[str] = mapped_column(
        Enum("inherited_from_site", name="grouped_news_topic_method"),
        default="inherited_from_site",
        server_default="inherited_from_site",
        nullable=False,
    )


class CustomTopicFeedback(Base):
    __tablename__ = "custom_topic_feedback"
    __table_args__ = (
        Index("ix_custom_topic_feedback_topic_id", "custom_topic_id"),
        Index("ix_custom_topic_feedback_grouped_news_id", "grouped_news_id"),
        Index("ix_custom_topic_feedback_client_id", "client_id"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    custom_topic_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("custom_topics.id", ondelete="CASCADE"),
        nullable=False,
    )
    grouped_news_id: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        nullable=True,
    )
    draft_id: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        nullable=True,
    )
    label: Mapped[str] = mapped_column(
        Enum("relevant", "irrelevant", name="custom_topic_feedback_label"),
        nullable=False,
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    client_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("clients.id", ondelete="CASCADE"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.current_timestamp(),
        nullable=False,
    )


class GroupedNewsCustomTopic(Base):
    __tablename__ = "grouped_news_custom_topics"
    __table_args__ = (
        UniqueConstraint(
            "grouped_news_id",
            "custom_topic_id",
            name="uq_grouped_news_custom_topics_topic",
        ),
        Index(
            "ix_grouped_news_custom_topics_custom_topic_id",
            "custom_topic_id",
        ),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    grouped_news_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("grouped_news.id", ondelete="CASCADE"),
        nullable=False,
    )
    custom_topic_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("custom_topics.id", ondelete="CASCADE"),
        nullable=False,
    )
    relevance: Mapped[str] = mapped_column(
        Enum("exact", "related", name="custom_topic_relevance"),
        nullable=False,
    )
    confidence: Mapped[str | None] = mapped_column(
        Enum("high", "medium", "low", name="routing_confidence"),
        nullable=True,
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    matcher: Mapped[str | None] = mapped_column(String(32), nullable=True)
    topic_version: Mapped[int] = mapped_column(
        Integer,
        default=1,
        server_default="1",
        nullable=False,
    )
    matcher_version: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )
    decided_at: Mapped[datetime | None] = mapped_column(
        DATETIME_3,
        nullable=True,
    )


class EventHistory(Base):
    __tablename__ = "event_history"
    __table_args__ = (
        UniqueConstraint(
            "grouped_news_id",
            name="uq_event_history_grouped_news_id",
        ),
        Index("ix_event_history_expires_at", "expires_at"),
        Index("ix_event_history_anchor_key", "anchor_key"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    grouped_news_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        nullable=False,
    )
    anchor_key: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[str] = mapped_column(String(1024), nullable=False)
    snippet: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    origin: Mapped[str] = mapped_column(
        Enum("grouping", name="event_history_origin"),
        default="grouping",
        server_default="grouping",
        nullable=False,
    )
    # Reserved for the next iteration; never populated in this stage.
    embedding: Mapped[list[float] | None] = mapped_column(JSON, nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    embedding_version: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )
    embedded_at: Mapped[datetime | None] = mapped_column(
        DATETIME_3,
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(DATETIME_3, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DATETIME_3, nullable=False)


class Draft(TimestampMixin, Base):
    __tablename__ = "drafts"
    __table_args__ = (
        UniqueConstraint(
            "channel_id",
            "grouped_news_id",
            name="uq_drafts_channel_grouped_news",
        ),
        Index("ix_drafts_channel_status", "channel_id", "status"),
        Index("ix_drafts_grouped_news_id", "grouped_news_id"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    channel_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("channels.id", ondelete="CASCADE"),
        nullable=False,
    )
    grouped_news_id: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("grouped_news.id", ondelete="SET NULL"),
        nullable=True,
    )
    version: Mapped[int] = mapped_column(INTEGER_UNSIGNED, default=1, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    source_links: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)
    generation_meta: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    image_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    image_urls: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    image_file_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    image_file_ids: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(
        Enum("pending", "approved", "rejected", "published", "expired", name="draft_status"),
        nullable=False,
    )
    created_by_client_id: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("clients.id", ondelete="SET NULL"),
        nullable=True,
    )
    decided_by_client_id: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("clients.id", ondelete="SET NULL"),
        nullable=True,
    )
    source: Mapped[str] = mapped_column(
        Enum("generated", "manual", name="draft_source"),
        default="generated",
        server_default="generated",
        nullable=False,
    )
    decided_at: Mapped[datetime | None] = mapped_column(DATETIME_3, nullable=True)


class ConsumptionJournal(Base):
    __tablename__ = "consumption_journal"
    __table_args__ = (
        UniqueConstraint(
            "channel_id",
            "grouped_news_id",
            name="uq_consumption_journal_channel_group",
        ),
        Index("ix_consumption_journal_grouped_news_id", "grouped_news_id"),
        Index("ix_consumption_journal_channel_id", "channel_id"),
        Index("ix_consumption_journal_consumed_at", "consumed_at"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    channel_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("channels.id", ondelete="CASCADE"),
        nullable=False,
    )
    grouped_news_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        nullable=False,
    )
    anchor_key: Mapped[str] = mapped_column(String(255), nullable=False)
    kind: Mapped[str] = mapped_column(
        Enum("draft", "auto", "skipped", name="consumption_journal_kind"),
        nullable=False,
    )
    consumed_at: Mapped[datetime] = mapped_column(DATETIME_3, nullable=False)


class LlmUsage(Base):
    __tablename__ = "llm_usage"
    __table_args__ = (
        Index(
            "ix_llm_usage_channel_created",
            "channel_id",
            "created_at",
        ),
        Index("ix_llm_usage_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    channel_id: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("channels.id", ondelete="SET NULL"),
        nullable=True,
    )
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    prompt_tokens: Mapped[int] = mapped_column(
        INTEGER_UNSIGNED,
        default=0,
        server_default="0",
        nullable=False,
    )
    completion_tokens: Mapped[int] = mapped_column(
        INTEGER_UNSIGNED,
        default=0,
        server_default="0",
        nullable=False,
    )
    total_tokens: Mapped[int] = mapped_column(
        INTEGER_UNSIGNED,
        default=0,
        server_default="0",
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(DATETIME_3, nullable=False)


class DraftPreview(Base):
    __tablename__ = "draft_previews"
    __table_args__ = (
        UniqueConstraint("draft_id", "client_id", name="uq_draft_previews_draft_client"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    draft_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("drafts.id", ondelete="CASCADE"),
        nullable=False,
    )
    client_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("clients.id", ondelete="CASCADE"),
        nullable=False,
    )
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    is_current: Mapped[int] = mapped_column(
        SMALLINT_AS_TINYINT,
        default=1,
        server_default="1",
        nullable=False,
    )


class Publication(TimestampMixin, Base):
    __tablename__ = "publications"
    __table_args__ = (
        UniqueConstraint(
            "channel_id",
            "tg_message_id",
            name="uq_publications_channel_tg_message_id",
        ),
        Index("ix_publications_channel_published_at", "channel_id", "published_at"),
        Index("ix_publications_status_created_at", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    draft_id: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("drafts.id", ondelete="SET NULL"),
        unique=True,
        nullable=True,
    )
    channel_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("channels.id", ondelete="CASCADE"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        Enum("sending", "sent", "failed", name="publication_status"),
        default="sending",
        nullable=False,
    )
    tg_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DATETIME_3, nullable=True)
    error: Mapped[str | None] = mapped_column(String(512), nullable=True)


class NotificationLog(Base):
    __tablename__ = "notification_log"
    __table_args__ = (Index("ix_notification_log_client_created_at", "client_id", "created_at"),)

    id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        primary_key=True,
        autoincrement=True,
    )
    client_id: Mapped[int] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("clients.id"),
        nullable=False,
    )
    channel_id: Mapped[int | None] = mapped_column(
        BIGINT_UNSIGNED,
        ForeignKey("channels.id", ondelete="SET NULL"),
        nullable=True,
    )
    kind: Mapped[str] = mapped_column(
        Enum(
            "rights_lost",
            "bot_removed",
            "channel_deleted",
            "gen_failed",
            "reactivated",
            "published",
            "publish_stale",
            "system_notice",
            name="notification_kind",
        ),
        nullable=False,
    )
    payload: Mapped[dict | list | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DATETIME_3, nullable=False)

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import (
    Client,
    Draft,
    EventCluster,
    NewsItem as NewsItemModel,
    Publication,
    Source,
    Topic,
)


@dataclass(frozen=True, slots=True)
class NewsItem:
    source_code: str
    external_id: str
    topic_code: str
    url: str | None
    title: str
    body: str | None
    image_url: str | None
    published_at: datetime | None


async def upsert_client(
    session: AsyncSession,
    tg_user_id: int,
    tg_chat_id: int,
    username: str | None = None,
    first_name: str | None = None,
) -> int:
    statement = mysql_insert(Client).values(
        tg_user_id=tg_user_id,
        tg_chat_id=tg_chat_id,
        username=username,
        first_name=first_name,
    )
    statement = statement.on_duplicate_key_update(
        tg_chat_id=statement.inserted.tg_chat_id,
        username=statement.inserted.username,
        first_name=statement.inserted.first_name,
        updated_at=datetime.utcnow(),
    )
    await session.execute(statement)

    client_id = await session.scalar(
        select(Client.id).where(Client.tg_user_id == tg_user_id)
    )
    if client_id is None:
        raise RuntimeError("Client upsert completed without returning a client id")
    return client_id


async def upsert_news_item(session: AsyncSession, news_item: NewsItem) -> bool:
    source_id = await session.scalar(
        select(Source.id).where(Source.code == news_item.source_code)
    )
    if source_id is None:
        raise ValueError(f"Unknown source code: {news_item.source_code}")

    topic_id = await session.scalar(
        select(Topic.id).where(Topic.code == news_item.topic_code)
    )
    if topic_id is None:
        raise ValueError(f"Unknown topic code: {news_item.topic_code}")

    fetched_at = datetime.utcnow()
    statement = mysql_insert(NewsItemModel).values(
        source_id=source_id,
        topic_id=topic_id,
        external_id=news_item.external_id,
        dedup_hash=None,
        url=news_item.url,
        title=news_item.title,
        body=news_item.body,
        image_url=news_item.image_url,
        tg_file_id=None,
        published_at=news_item.published_at,
        fetched_at=fetched_at,
        expires_at=fetched_at + timedelta(hours=72),
        status="new",
        cluster_id=None,
    )
    result = await session.execute(statement.prefix_with("IGNORE"))
    return result.rowcount == 1


async def count_news_by_topic(session: AsyncSession) -> dict[str, int]:
    statement = (
        select(Topic.code, func.count(NewsItemModel.id))
        .select_from(Topic)
        .outerjoin(NewsItemModel, NewsItemModel.topic_id == Topic.id)
        .group_by(Topic.id, Topic.code)
    )
    result = await session.execute(statement)
    return {topic_code: count for topic_code, count in result.all()}


async def pick_fresh_cluster(
    session: AsyncSession,
    channel_id: int,
) -> EventCluster | None:
    raise NotImplementedError("block 5")


async def create_draft(
    session: AsyncSession,
    channel_id: int,
    cluster_id: int | None,
    text: str,
    image_url: str | None = None,
    image_file_id: str | None = None,
) -> int:
    raise NotImplementedError("block 5")


async def create_publication(
    session: AsyncSession,
    draft_id: int,
    channel_id: int,
) -> int:
    raise NotImplementedError("block 5")


async def mark_publication_sent(
    session: AsyncSession,
    publication_id: int,
    tg_message_id: int,
    published_at: datetime | None = None,
) -> None:
    raise NotImplementedError("block 5")


async def mark_publication_failed(
    session: AsyncSession,
    publication_id: int,
    error: str,
) -> None:
    raise NotImplementedError("block 5")

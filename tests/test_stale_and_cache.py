from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, update

from db import models as m
from db import repos
from db.session import utcnow
from worker.main import recover_stale_publications
from worker.publishing import _send_post


@pytest.mark.asyncio
async def test_fail_stale_publications(
    session_factory, make_channel, make_draft
):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=950001, tg_channel_id=-100950000001
        )
        draft = await make_draft(session, channel.id, status="approved")
        publication_id = await repos.create_publication_sending(
            session, draft.id, channel.id
        )
        await session.commit()
        await session.execute(
            update(m.Publication)
            .where(m.Publication.id == publication_id)
            .values(created_at=utcnow() - timedelta(minutes=20))
        )
        await session.commit()

        stale = await repos.fail_stale_publications(session, older_than_minutes=15)
        await session.commit()

        status = await session.scalar(
            select(m.Publication.status).where(
                m.Publication.id == publication_id
            )
        )

    assert len(stale) == 1
    assert stale[0]["draft_id"] == draft.id
    assert status == "failed"


@pytest.mark.asyncio
async def test_fail_stale_publications_does_not_overwrite_sent(
    session_factory, make_channel, make_draft
):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=950003, tg_channel_id=-100950000003
        )
        draft = await make_draft(session, channel.id, status="approved")
        publication_id = await repos.create_publication_sending(
            session, draft.id, channel.id
        )
        await repos.mark_publication_sent(session, publication_id, 12345)
        await session.execute(
            update(m.Publication)
            .where(m.Publication.id == publication_id)
            .values(created_at=utcnow() - timedelta(minutes=20))
        )
        await session.commit()

        stale = await repos.fail_stale_publications(session, older_than_minutes=15)
        await session.commit()
        status = await session.scalar(
            select(m.Publication.status).where(
                m.Publication.id == publication_id
            )
        )

    assert stale == []
    assert status == "sent"


@pytest.mark.asyncio
async def test_recover_stale_publications_notifies_owner(
    session_factory, make_channel, make_draft
):
    async with session_factory() as session:
        channel = await make_channel(
            session, tg_user_id=950002, tg_channel_id=-100950000002
        )
        draft = await make_draft(session, channel.id, status="approved")
        publication_id = await repos.create_publication_sending(
            session, draft.id, channel.id
        )
        await session.commit()
        await session.execute(
            update(m.Publication)
            .where(m.Publication.id == publication_id)
            .values(created_at=utcnow() - timedelta(minutes=20))
        )
        await session.commit()

    bot = AsyncMock()
    ctx = {"session_factory": session_factory, "bot": bot}
    await recover_stale_publications(ctx)

    async with session_factory() as session:
        log = await session.scalar(
            select(m.NotificationLog).where(
                m.NotificationLog.kind == "publish_stale"
            )
        )
    assert log is not None
    bot.send_message.assert_awaited()


@pytest.mark.asyncio
async def test_image_cache_store_and_get(session_factory):
    url = "https://img.example/1.jpg"
    async with session_factory() as session:
        await repos.store_image_file_id(session, url, "file-1")
        await session.commit()
        cached = await repos.get_cached_file_ids(session, [url])
        assert cached == {url: "file-1"}

        await repos.store_image_file_id(session, url, "file-2")
        await session.commit()
        cached = await repos.get_cached_file_ids(session, [url])
        assert cached == {url: "file-2"}


@pytest.mark.asyncio
async def test_send_post_uses_cached_file_id(session_factory):
    url = "https://img.example/1.jpg"
    async with session_factory() as session:
        await repos.store_image_file_id(session, url, "cached-file")
        await session.commit()

    bot = AsyncMock()
    bot.send_photo = AsyncMock(
        return_value=SimpleNamespace(message_id=1, photo=[])
    )
    draft = SimpleNamespace(
        id=1,
        text="post",
        image_file_ids=None,
        image_file_id=None,
        image_urls=[url],
        image_url=None,
    )
    channel = SimpleNamespace(tg_channel_id=-1001)

    async with session_factory() as session:
        await _send_post(
            {"bot": bot}, draft, channel, "post", "photo", session=session
        )
        await session.commit()

    assert bot.send_photo.await_args.kwargs["photo"] == "cached-file"


@pytest.mark.asyncio
async def test_send_post_stores_uploaded_file_id(session_factory):
    url = "https://img.example/new.jpg"
    bot = AsyncMock()
    bot.send_photo = AsyncMock(
        return_value=SimpleNamespace(
            message_id=1,
            photo=[SimpleNamespace(file_id="fresh-file")],
        )
    )
    draft = SimpleNamespace(
        id=2,
        text="post",
        image_file_ids=None,
        image_file_id=None,
        image_urls=[url],
        image_url=None,
    )
    channel = SimpleNamespace(tg_channel_id=-1001)

    async with session_factory() as session:
        await _send_post(
            {"bot": bot}, draft, channel, "post", "photo", session=session
        )
        await session.commit()
        cached = await repos.get_cached_file_ids(session, [url])

    assert cached == {url: "fresh-file"}

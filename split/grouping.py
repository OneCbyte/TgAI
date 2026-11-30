import json
import logging
import re
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from contracts.clusters import group_fingerprint
from db import repos
from split.dev import DevSplit


logger = logging.getLogger(__name__)


class GroupingValidationError(ValueError):
    pass


def _extract_json(raw: str) -> dict:
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise GroupingValidationError(f"LLM returned invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise GroupingValidationError("LLM response must be a JSON object")
    return data


def validate_group_response(
    raw: str,
    *,
    item_ids: set[int],
    existing_ids: set[int],
) -> list[dict]:
    data = _extract_json(raw)
    groups = data.get("groups")
    if not isinstance(groups, list) or not groups:
        raise GroupingValidationError("groups must be a non-empty list")

    seen: set[int] = set()
    normalized: list[dict] = []
    for group in groups:
        if not isinstance(group, dict):
            raise GroupingValidationError("every group must be an object")
        title = str(group.get("title") or "").strip()
        raw_ids = group.get("news_item_ids")
        if not isinstance(raw_ids, list) or not raw_ids:
            raise GroupingValidationError("news_item_ids must be a non-empty list")
        item_list: list[int] = []
        for value in raw_ids:
            if not isinstance(value, int) or isinstance(value, bool):
                raise GroupingValidationError("news_item_ids must contain integers")
            if value not in item_ids:
                raise GroupingValidationError(f"unknown news_item_id {value}")
            if value in seen:
                raise GroupingValidationError(f"news_item_id {value} is duplicated")
            seen.add(value)
            item_list.append(value)

        existing_id = group.get("existing_grouped_news_id")
        if existing_id is not None:
            if not isinstance(existing_id, int) or isinstance(existing_id, bool):
                raise GroupingValidationError(
                    "existing_grouped_news_id must be an integer or null"
                )
            if existing_id not in existing_ids:
                raise GroupingValidationError(
                    f"unknown existing_grouped_news_id {existing_id}"
                )

        normalized.append(
            {
                "title": title,
                "news_item_ids": item_list,
                "existing_grouped_news_id": existing_id,
            }
        )

    missing = item_ids - seen
    if missing:
        raise GroupingValidationError(
            f"LLM did not assign news_item_ids: {sorted(missing)}"
        )
    return normalized


class GroupingSplitter(DevSplit):
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        llm_client,
        *,
        max_items: int = 60,
        existing_limit: int = 20,
        parsers: dict | None = None,
    ) -> None:
        super().__init__(session_factory, parsers=parsers)
        self.llm_client = llm_client
        self.max_items = max_items
        self.existing_limit = existing_limit

    async def cluster(self, topic_code: str) -> int:
        canonical = repos.resolve_topic_code(topic_code)

        async with self.session_factory() as session:
            rows = await repos.get_new_items(
                session,
                canonical,
                limit=self.max_items,
            )
            if not rows:
                return 0
            existing = await repos.get_recent_grouped_news(
                session,
                canonical,
                limit=self.existing_limit,
            )
            source_names = await repos.list_source_names(session)

        items = [
            {
                "news_item_id": row.id,
                "source_id": row.source_id,
                "source_name": source_names.get(
                    row.source_id,
                    str(row.source_id),
                ),
                "title": row.title,
                "snippet": row.snippet
                or (row.body[:300] if row.body else ""),
                "body": row.body,
                "url": row.url,
                "published_at": row.published_at,
            }
            for row in rows
        ]
        existing_payload = [
            {
                "grouped_news_id": group.id,
                "title": group.title,
            }
            for group in existing
        ]
        messages = self._build_messages(canonical, items, existing_payload)
        raw = await self.llm_client.chat(
            messages,
            json_mode=True,
            timeout=60,
        )
        groups = validate_group_response(
            raw,
            item_ids={item["news_item_id"] for item in items},
            existing_ids={group["grouped_news_id"] for group in existing_payload},
        )

        items_by_id = {item["news_item_id"]: item for item in items}
        existing_by_id = {
            group["grouped_news_id"]: group for group in existing_payload
        }
        processed = 0
        async with self.session_factory() as session:
            for group in groups:
                existing_id = group["existing_grouped_news_id"]
                if existing_id is not None:
                    grouped_news_id = existing_id
                    title = existing_by_id[existing_id]["title"]
                else:
                    fingerprint = group_fingerprint(
                        canonical,
                        [str(item_id) for item_id in group["news_item_ids"]],
                    )
                    title = group["title"] or items_by_id[
                        group["news_item_ids"][0]
                    ]["title"]
                    grouped_news_id = await repos.insert_grouped_news(
                        session,
                        canonical,
                        fingerprint,
                        title=title,
                    )
                    if grouped_news_id is None:
                        existing_group = (
                            await repos.get_grouped_news_by_fingerprint(
                                session,
                                fingerprint,
                            )
                        )
                        if existing_group is None:
                            raise GroupingValidationError(
                                "failed to resolve grouped_news by fingerprint"
                            )
                        grouped_news_id = existing_group.id

                await repos.attach_items_to_group(
                    session,
                    group["news_item_ids"],
                    grouped_news_id,
                )
                position = await repos.count_grouped_news_sources(
                    session,
                    grouped_news_id,
                )
                for offset, item_id in enumerate(group["news_item_ids"]):
                    item = items_by_id[item_id]
                    await repos.insert_grouped_news_source_data(
                        session,
                        grouped_news_id=grouped_news_id,
                        news_item_id=item_id,
                        source_id=item["source_id"],
                        source_name=item["source_name"],
                        title=item["title"],
                        body=item["body"],
                        url=item["url"],
                        published_at=item["published_at"],
                        position=position + offset,
                    )
                processed += 1

            await repos.update_topic_last_grouped(session, canonical)
            await session.commit()

        logger.info(
            "grouped topic=%s items=%s groups=%s",
            canonical,
            len(items),
            processed,
        )
        return processed

    def _build_messages(
        self,
        topic_code: str,
        items: list[dict],
        existing_groups: list[dict],
    ) -> list[dict]:
        system = (
            "Ты группируешь новости по смыслу заголовка. "
            "Не выделяй факты и не оценивай достоверность. "
            "Каждая новость должна попасть ровно в одну группу. "
            "Одинаковые события из разных источников объединяй в одну группу. "
            "Если новость продолжает уже существующую группу, укажи "
            "existing_grouped_news_id; иначе null. "
            "Верни только JSON без markdown: "
            '{"groups":[{"existing_grouped_news_id":null,'
            '"title":"...", "news_item_ids":[1,2]}]}.'
        )
        payload = {
            "topic_code": topic_code,
            "existing_groups": existing_groups,
            "items": [
                {
                    "news_item_id": item["news_item_id"],
                    "source_name": item["source_name"],
                    "title": item["title"],
                    "snippet": item["snippet"],
                    "published_at": (
                        item["published_at"].isoformat()
                        if isinstance(item["published_at"], datetime)
                        else item["published_at"]
                    ),
                }
                for item in items
            ],
        }
        return [
            {"role": "system", "content": system},
            {
                "role": "user",
                "content": json.dumps(payload, ensure_ascii=False),
            },
        ]


__all__ = [
    "GroupingSplitter",
    "GroupingValidationError",
    "validate_group_response",
]

import json
import logging
import re
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from contracts.clusters import group_fingerprint
from db import repos
from gen.generate import load_prompt
from llm.usage import usage_scope
from split.broad_topics import collect_inherited_topic_ids
from split.candidates import select_group_candidates
from split.dev import DevSplit
from split.event_history import build_event_history_payload


logger = logging.getLogger(__name__)


MAX_GROUP_TITLE_CHARS = 150

GROUP_FIELDS = frozenset(
    {"existing_grouped_news_id", "title", "news_item_ids"}
)
FORBIDDEN_GROUP_FIELDS = frozenset(
    {
        "item_indexes",
        "clusters",
        "facts",
        "opinions",
        "summary",
        "url",
        "source_name",
        "body",
    }
)
TOP_LEVEL_FIELDS = frozenset({"groups"})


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
    extra_top_level = set(data) - TOP_LEVEL_FIELDS
    if extra_top_level:
        logger.warning(
            "grouping response has extra top-level fields: %s",
            sorted(extra_top_level),
        )

    groups = data.get("groups")
    if not isinstance(groups, list) or not groups:
        raise GroupingValidationError("groups must be a non-empty list")

    seen: set[int] = set()
    seen_existing: set[int] = set()
    normalized: list[dict] = []
    for group in groups:
        if not isinstance(group, dict):
            raise GroupingValidationError("every group must be an object")
        forbidden_fields = set(group) & FORBIDDEN_GROUP_FIELDS
        if forbidden_fields:
            raise GroupingValidationError(
                f"forbidden group fields: {sorted(forbidden_fields)}"
            )
        extra_fields = set(group) - GROUP_FIELDS
        if extra_fields:
            logger.warning(
                "grouping response has extra group fields: %s",
                sorted(extra_fields),
            )

        raw_title = group.get("title")
        if raw_title is not None and not isinstance(raw_title, str):
            raise GroupingValidationError("title must be a string or null")
        title = (raw_title or "").strip()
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
            if existing_id in seen_existing:
                raise GroupingValidationError(
                    f"existing_grouped_news_id {existing_id} appears "
                    "in more than one group"
                )
            seen_existing.add(existing_id)
        elif len(title) > MAX_GROUP_TITLE_CHARS:
            raise GroupingValidationError(
                f"title is too long for a new group: {len(title)} > "
                f"{MAX_GROUP_TITLE_CHARS}"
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
        max_items: int = repos.GROUPING_MAX_ITEMS,
        existing_limit: int = repos.GROUPING_EXISTING_LIMIT,
        parsers: dict | None = None,
    ) -> None:
        super().__init__(session_factory, parsers=parsers)
        self.llm_client = llm_client
        self.max_items = max_items
        self.existing_limit = existing_limit

    async def cluster(self) -> int:
        async with self.session_factory() as session:
            rows = await repos.get_new_items(
                session,
                limit=self.max_items,
            )
            if not rows:
                return 0
            existing = await repos.get_recent_grouped_news(
                session,
                limit=repos.GROUPING_INDEX_MAX_GROUPS,
            )
            source_names = await repos.list_source_names(session)
            topic_codes = await repos.get_topic_codes(session)
            source_kinds = await repos.get_source_kinds(session)

        items = [
            {
                "news_item_id": row.id,
                "external_id": row.external_id,
                "topic_id": row.topic_id,
                "topic_code": topic_codes.get(row.topic_id),
                "source_id": row.source_id,
                "source_name": source_names.get(
                    row.source_id,
                    str(row.source_id),
                ),
                "title": row.title,
                "snippet": row.snippet
                or (row.body[:300] if row.body else ""),
                "body": row.body or row.snippet,
                "image_urls": row.image_urls
                or ([row.image_url] if row.image_url else None),
                "url": row.url,
                "published_at": row.published_at,
            }
            for row in rows
        ]
        candidates = select_group_candidates(
            items,
            existing,
            limit=self.existing_limit,
        )
        existing_payload = [
            {
                "grouped_news_id": group.id,
                "title": group.title,
            }
            for group in candidates
        ]
        messages = self._build_messages(items, existing_payload)
        with usage_scope(purpose="grouping"):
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
        processed_item_ids: list[int] = []
        async with self.session_factory() as session:
            for group in groups:
                existing_id = group["existing_grouped_news_id"]
                created_new = False
                if existing_id is not None:
                    grouped_news_id = existing_id
                    title = existing_by_id[existing_id]["title"]
                    await repos.extend_grouped_news_expiry(
                        session,
                        grouped_news_id,
                    )
                else:
                    first_item = items_by_id[group["news_item_ids"][0]]
                    external_ids = [
                        items_by_id[item_id]["external_id"]
                        for item_id in group["news_item_ids"]
                    ]
                    fingerprint = group_fingerprint(external_ids)
                    title = (
                        group["title"]
                        or first_item["title"]
                    ).strip()
                    title = title[:MAX_GROUP_TITLE_CHARS]
                    grouped_news_id = await repos.insert_grouped_news(
                        session,
                        first_item["topic_code"] or "all",
                        fingerprint,
                        title=title,
                    )
                    if grouped_news_id is not None:
                        created_new = True
                    else:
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
                        await repos.extend_grouped_news_expiry(
                            session,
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
                        snippet=item["snippet"],
                        image_urls=item["image_urls"],
                        url=item["url"],
                        published_at=item["published_at"],
                        position=position + offset,
                    )
                if created_new:
                    history = build_event_history_payload(
                        group["news_item_ids"],
                        items_by_id,
                    )
                    if history is not None:
                        await repos.insert_event_history(
                            session,
                            grouped_news_id=grouped_news_id,
                            title=title,
                            **history,
                        )
                    inherited_topics = collect_inherited_topic_ids(
                        group["news_item_ids"],
                        items_by_id,
                        source_kinds,
                        topic_codes,
                    )
                    if inherited_topics:
                        await repos.insert_grouped_news_topics(
                            session,
                            grouped_news_id,
                            inherited_topics,
                        )
                processed_item_ids.extend(group["news_item_ids"])
                processed += 1

            await repos.delete_news_items(session, processed_item_ids)
            await session.commit()

        logger.info(
            "grouped items=%s groups=%s",
            len(items),
            processed,
        )
        return processed

    def _build_messages(
        self,
        items: list[dict],
        existing_groups: list[dict],
    ) -> list[dict]:
        prompt = load_prompt("grouping_v1")
        payload = {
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
        payload_json = json.dumps(payload, ensure_ascii=False)
        user_template = prompt.get("user")
        user_content = (
            user_template.format(payload_json=payload_json)
            if user_template
            else payload_json
        )
        return [
            {
                "role": "system",
                "content": prompt.get("system", "").strip(),
            },
            {"role": "user", "content": user_content},
        ]


__all__ = [
    "GroupingSplitter",
    "GroupingValidationError",
    "MAX_GROUP_TITLE_CHARS",
    "FORBIDDEN_GROUP_FIELDS",
    "validate_group_response",
]

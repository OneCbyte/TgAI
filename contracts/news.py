import hashlib
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator


class NewsSource(str, Enum):
    LENTA = "lenta"
    TG_PRESET = "tg_preset"
    NEWS_TBD = "news_tbd"


class NewsItem(BaseModel):
    source_code: NewsSource
    external_id: str
    topic_code: str
    url: str | None = None
    title: str
    body: str | None = None
    image_url: str | None = None
    published_at: datetime | None = None
    fetched_at: datetime
    extra_data: dict[str, Any] = Field(default_factory=dict, alias="extra")

    _extra: dict[str, Any] = PrivateAttr(default_factory=dict)

    model_config = ConfigDict(
        populate_by_name=True,
        extra="ignore",
    )

    @model_validator(mode="before")
    @classmethod
    def collect_source_extras(cls, values: Any) -> Any:
        if not isinstance(values, dict):
            return values

        values = dict(values)
        known_fields = {
            "source_code",
            "external_id",
            "topic_code",
            "url",
            "title",
            "body",
            "image_url",
            "published_at",
            "fetched_at",
            "extra_data",
        }

        explicit_extra = values.pop("extra", None)
        if explicit_extra is None:
            explicit_extra = values.pop("extra_data", {})
        else:
            values.pop("extra_data", None)

        source_extras = {
            key: values.pop(key)
            for key in list(values)
            if key not in known_fields
        }

        if isinstance(explicit_extra, dict):
            values["extra"] = {**source_extras, **explicit_extra}
        else:
            values["extra"] = explicit_extra

        return values

    @model_validator(mode="after")
    def cache_extra(self) -> "NewsItem":
        self._extra = self.extra_data
        return self

    def dedup_hash(self) -> str:
        value = f"{self.source_code.value}|{self.external_id}"
        return hashlib.sha256(value.encode("utf-8")).hexdigest()


__all__ = ["NewsSource", "NewsItem"]

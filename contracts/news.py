import hashlib
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator


class NewsSource(str, Enum):
    """Legacy source codes kept for backward compatibility.

    ``NewsItem.source_code`` is now a free-form string, so new sources do not
    need to be added to this enum.
    """

    LENTA = "lenta"
    RBC = "rbc"
    TG_PRESET = "tg_preset"
    NEWS_TBD = "news_tbd"


class NewsItem(BaseModel):
    source_code: str
    external_id: str
    topic_code: str | None = None
    url: str | None = None
    title: str
    snippet: str | None = None
    body: str | None = None
    image_url: str | None = None
    image_urls: list[str] = Field(default_factory=list)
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
        raw_images = (
            values.get("image_urls")
            or values.get("images")
            or values.get("image_url")
            or values.get("image")
        )
        if isinstance(raw_images, str):
            image_urls = [raw_images] if raw_images else []
        else:
            image_values = (
                raw_images if isinstance(raw_images, (list, tuple)) else [raw_images]
            )
            image_urls = []
            for image in image_values:
                if isinstance(image, str) and image:
                    image_urls.append(image)
                elif isinstance(image, dict):
                    url = image.get("url") or image.get("src") or image.get("image_url")
                    if isinstance(url, str) and url:
                        image_urls.append(url)
        values["image_urls"] = list(dict.fromkeys(image_urls))
        values["image_url"] = values["image_urls"][0] if values["image_urls"] else None

        known_fields = {
            "source_code",
            "external_id",
            "topic_code",
            "url",
            "title",
            "snippet",
            "body",
            "image_url",
            "image_urls",
            "images",
            "image",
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
        value = f"{self.source_code}|{self.external_id}"
        return hashlib.sha256(value.encode("utf-8")).hexdigest()


__all__ = ["NewsSource", "NewsItem"]

import hashlib

from pydantic import BaseModel, Field, ValidationError


class ClusterItem(BaseModel):
    external_id: str
    title: str
    url: str | None = None
    summary: str | None = None


class Cluster(BaseModel):
    summary: str
    item_indexes: list[int]
    facts: list[str] = Field(default_factory=list)
    items: list[ClusterItem] = Field(default_factory=list)


class ClusterBatchResponse(BaseModel):
    clusters: list[Cluster]


class ClusterValidationError(ValueError):
    pass


def validate_cluster_response(
    raw_json: dict,
    batch_size: int,
) -> ClusterBatchResponse:
    if batch_size < 0:
        raise ClusterValidationError("batch_size must be non-negative")

    try:
        response = ClusterBatchResponse.model_validate(raw_json)
    except ValidationError as exc:
        raise ClusterValidationError(f"Invalid cluster response: {exc}") from exc

    seen_indexes: set[int] = set()
    for cluster in response.clusters:
        for fact in cluster.facts:
            if not fact.strip():
                raise ClusterValidationError("cluster facts must not be empty")
        for item_index in cluster.item_indexes:
            if item_index < 0 or item_index >= batch_size:
                raise ClusterValidationError(
                    f"item index {item_index} is outside the batch range "
                    f"[0, {batch_size})"
                )
            if item_index in seen_indexes:
                raise ClusterValidationError(
                    f"item index {item_index} appears in more than one cluster"
                )
            seen_indexes.add(item_index)

    return response


def analysis_fingerprint(topic_code: str, external_ids: list[str]) -> str:
    value = f"{topic_code}|" + "|".join(sorted(external_ids))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


__all__ = [
    "ClusterItem",
    "Cluster",
    "ClusterBatchResponse",
    "ClusterValidationError",
    "validate_cluster_response",
    "analysis_fingerprint",
]

import hashlib


def group_fingerprint(topic_code: str, external_ids: list[str]) -> str:
    value = f"{topic_code}|" + "|".join(sorted(external_ids))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


__all__ = ["group_fingerprint"]

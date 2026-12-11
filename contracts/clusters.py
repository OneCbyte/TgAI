import hashlib


def group_fingerprint(external_ids: list[str]) -> str:
    value = "|".join(sorted(external_ids))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


__all__ = ["group_fingerprint"]

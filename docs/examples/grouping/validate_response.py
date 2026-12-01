"""Проверить пример ответа группировщика без БД и без вызова LLM.

Запуск из корня репозитория:
    python docs/examples/grouping/validate_response.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from split.grouping import validate_group_response  # noqa: E402


def main() -> None:
    request = json.loads(
        (BASE / "request.json").read_text(encoding="utf-8")
    )
    response = (BASE / "response.json").read_text(encoding="utf-8")

    groups = validate_group_response(
        response,
        item_ids={
            item["news_item_id"]
            for item in request["items"]
        },
        existing_ids={
            group["grouped_news_id"]
            for group in request["existing_groups"]
        },
    )
    print(json.dumps(groups, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

import asyncio
import json
from pathlib import Path

from parsers.lenta import LentaParser


async def main() -> None:
    items = await LentaParser().get_news("russia", rubric_code="1", size=20)
    fixture_path = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "lenta.json"
    fixture_path.parent.mkdir(parents=True, exist_ok=True)

    fixture_data = [item.model_dump(mode="json") for item in items]
    fixture_path.write_text(
        json.dumps(fixture_data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Сохранено новостей: {len(fixture_data)} ({fixture_path})")


if __name__ == "__main__":
    asyncio.run(main())

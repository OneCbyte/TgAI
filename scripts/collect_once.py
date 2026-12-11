import asyncio
import sys

from db import repos
from db.session import make_engine, make_session_factory
from llm.deepseek import build_grouper_client
from split.grouping import GroupingSplitter


async def main() -> None:
    engine = make_engine()

    try:
        session_factory = make_session_factory(engine)
        split = GroupingSplitter(
            session_factory,
            build_grouper_client(),
        )

        source_id = int(sys.argv[1]) if len(sys.argv) > 1 else None
        if source_id is None:
            async with session_factory() as session:
                ready = await repos.get_ripe_sources(session)
            if not ready:
                print("Нет готовых источников")
                return
            source_id = ready[0].id

        collected = await split.collect(source_id)
        grouped = await split.cluster()

        print(f"source_id = {source_id}")
        print(f"collected = {collected}")
        print(f"grouped = {grouped}")
        if collected == 0:
            print(
                "Новых новостей нет: источник не дал новых материалов "
                "или они уже обработаны (news_seen, TTL 72 часа)."
            )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

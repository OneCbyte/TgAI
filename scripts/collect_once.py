import asyncio
import sys

from config import settings
from db.session import make_engine, make_session_factory
from llm.deepseek import build_grouper_client
from split.dev import DevSplit
from split.grouping import GroupingSplitter


async def main() -> None:
    topic_code = sys.argv[1] if len(sys.argv) > 1 else "russia"
    engine = make_engine()

    try:
        session_factory = make_session_factory(engine)
        if settings.use_stubs:
            split = DevSplit(session_factory)
        else:
            split = GroupingSplitter(
                session_factory,
                build_grouper_client(),
            )

        collected = await split.collect(topic_code)
        grouped = await split.cluster(topic_code)

        print(f"collected = {collected}")
        print(f"grouped = {grouped}")
        if collected == 0:
            print(
                "Новых новостей нет: справочники могут быть пусты, "
                "или все найденные новости уже обработаны "
                "(news_seen, TTL 72 часа)."
            )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

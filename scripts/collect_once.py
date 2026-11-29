import asyncio
import sys

from db.session import make_engine, make_session_factory
from split.dev import DevSplit


async def main() -> None:
    topic_code = sys.argv[1] if len(sys.argv) > 1 else "russia"
    engine = make_engine()

    try:
        session_factory = make_session_factory(engine)
        split = DevSplit(session_factory)

        collected = await split.collect(topic_code)
        clustered = await split.cluster(topic_code)

        print(f"collected = {collected}")
        print(f"clustered = {clustered}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

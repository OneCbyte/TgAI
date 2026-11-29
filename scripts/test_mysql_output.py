import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from config import settings


async def main() -> None:
    engine = create_async_engine(settings.mysql_dsn)
    try:
        async with engine.connect() as connection:
            rows = (
                await connection.execute(
                    text(
                        "SELECT id, channel_id, LEFT(`text`, 120) AS preview "
                        "FROM drafts LIMIT 3"
                    )
                )
            ).all()
            for row in rows:
                print(f"ID={row.id} ch={row.channel_id}: {row.preview}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

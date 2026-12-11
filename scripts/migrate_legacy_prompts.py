"""Move legacy channel prompt fields into prompt_blocks.

Run before the migration that drops post_style/post_emotion columns.
"""

import argparse
import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from db.session import make_engine


STYLE_CODES = {"news", "digest", "mixed"}
EMOTION_CODES = {
    "aggressive": "aggressive",
    "melancholic": "pessimistic",
    "cheerful": "optimistic",
}


async def _active_block(
    conn,
    block_id: int | None,
    kind: str,
) -> int | None:
    if block_id is None:
        return None
    return await conn.scalar(
        text(
            "SELECT id FROM prompt_blocks "
            "WHERE id = :block_id AND kind = :kind AND is_active = 1"
        ),
        {"block_id": block_id, "kind": kind},
    )


async def _system_block(conn, kind: str, code: str) -> int | None:
    return await conn.scalar(
        text(
            "SELECT id FROM prompt_blocks "
            "WHERE kind = :kind AND code = :code AND is_system = 1"
        ),
        {"kind": kind, "code": code},
    )


async def _upsert_custom_block(
    conn,
    *,
    kind: str,
    channel_id: int,
    title: str,
    body: str,
) -> int:
    code = f"legacy_{kind}_{channel_id}"
    existing = await conn.scalar(
        text(
            "SELECT id FROM prompt_blocks "
            "WHERE kind = :kind AND code = :code"
        ),
        {"kind": kind, "code": code},
    )
    if existing is not None:
        await conn.execute(
            text(
                "UPDATE prompt_blocks "
                "SET title = :title, body = :body, is_active = 1 "
                "WHERE id = :block_id"
            ),
            {"title": title, "body": body, "block_id": existing},
        )
        return int(existing)

    result = await conn.execute(
        text(
            "INSERT INTO prompt_blocks "
            "(kind, code, title, body, is_system, channel_id, "
            " sort_order, version, is_active) "
            "VALUES (:kind, :code, :title, :body, 0, :channel_id, "
            "        100, 1, 1)"
        ),
        {
            "kind": kind,
            "code": code,
            "title": title,
            "body": body,
            "channel_id": channel_id,
        },
    )
    return int(result.lastrowid)


async def migrate(engine: AsyncEngine, *, dry_run: bool = False) -> dict[str, int]:
    stats = {
        "channels": 0,
        "styles_created": 0,
        "styles_linked": 0,
        "emotions_created": 0,
        "emotions_linked": 0,
        "styles_missing": 0,
    }
    async with engine.begin() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT channel_id, style_block_id, post_style, "
                    "       post_style_prompt, emotion_block_id, "
                    "       post_emotion, post_emotion_prompt "
                    "FROM channel_settings"
                )
            )
        ).mappings().all()

        for row in rows:
            stats["channels"] += 1
            channel_id = int(row["channel_id"])

            style_id = await _active_block(
                conn,
                row["style_block_id"],
                "style",
            )
            if style_id is None:
                legacy_style = (row["post_style_prompt"] or "").strip()
                if row["post_style"] == "custom" and legacy_style:
                    if dry_run:
                        style_id = -1
                        stats["styles_created"] += 1
                    else:
                        style_id = await _upsert_custom_block(
                            conn,
                            kind="style",
                            channel_id=channel_id,
                            title="Свой стиль",
                            body=legacy_style,
                        )
                        stats["styles_created"] += 1
                else:
                    style_code = row["post_style"]
                    if style_code not in STYLE_CODES:
                        style_code = "news"
                    style_id = await _system_block(
                        conn,
                        "style",
                        style_code,
                    )
                    if style_id is None:
                        style_id = await _system_block(
                            conn,
                            "style",
                            "news",
                        )
                if style_id is None:
                    stats["styles_missing"] += 1
                elif not dry_run and style_id > 0:
                    await conn.execute(
                        text(
                            "UPDATE channel_settings "
                            "SET style_block_id = :block_id "
                            "WHERE channel_id = :channel_id"
                        ),
                        {"block_id": style_id, "channel_id": channel_id},
                    )
                    stats["styles_linked"] += 1

            emotion_id = await _active_block(
                conn,
                row["emotion_block_id"],
                "emotion",
            )
            if emotion_id is None:
                legacy_emotion = (row["post_emotion_prompt"] or "").strip()
                if row["post_emotion"] == "custom" and legacy_emotion:
                    if dry_run:
                        stats["emotions_created"] += 1
                    else:
                        emotion_id = await _upsert_custom_block(
                            conn,
                            kind="emotion",
                            channel_id=channel_id,
                            title="Свой тон",
                            body=legacy_emotion,
                        )
                        stats["emotions_created"] += 1
                else:
                    emotion_code = EMOTION_CODES.get(row["post_emotion"])
                    if emotion_code:
                        emotion_id = await _system_block(
                            conn,
                            "emotion",
                            emotion_code,
                        )
                if emotion_id is not None and not dry_run:
                    await conn.execute(
                        text(
                            "UPDATE channel_settings "
                            "SET emotion_block_id = :block_id "
                            "WHERE channel_id = :channel_id"
                        ),
                        {"block_id": emotion_id, "channel_id": channel_id},
                    )
                    stats["emotions_linked"] += 1

    return stats


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Подтвердить запись миграции legacy-промптов.",
    )
    args = parser.parse_args()
    if not args.dry_run and not args.yes:
        print("Запись legacy-промптов требует --yes (или используйте --dry-run).")
        raise SystemExit(2)
    engine = make_engine()
    try:
        stats = await migrate(engine, dry_run=args.dry_run)
        print(stats)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

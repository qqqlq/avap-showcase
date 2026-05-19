"""
SQLite による Bot 状態管理（提案・スレッド・採用作品）。
"""
import aiosqlite
from datetime import datetime, timezone
from pathlib import Path

from .config import settings

DB_PATH = settings.state_db_path

CREATE_SQL = """
CREATE TABLE IF NOT EXISTS suggestions (
    message_id  INTEGER PRIMARY KEY,
    channel_id  INTEGER NOT NULL,
    work_id     TEXT NOT NULL,
    author      TEXT NOT NULL,
    title       TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending',
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS threads (
    thread_id   INTEGER PRIMARY KEY,
    slug        TEXT NOT NULL,
    work_id     TEXT NOT NULL,
    author      TEXT NOT NULL,
    title       TEXT NOT NULL,
    job_id      TEXT,
    youtube_url TEXT,
    status      TEXT NOT NULL DEFAULT 'generating',
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS adopted_works (
    work_id     TEXT PRIMARY KEY,
    adopted_at  TEXT NOT NULL
);
"""


async def init_db() -> None:
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript(CREATE_SQL)
        await db.commit()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── suggestions ──────────────────────────────────────────────────────────────

async def add_suggestion(message_id: int, channel_id: int, work_id: str,
                         author: str, title: str) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO suggestions VALUES (?,?,?,?,?,?,?)",
            (message_id, channel_id, work_id, author, title, "pending", _now()),
        )
        await db.commit()


async def get_suggestion_by_message(message_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM suggestions WHERE message_id=?", (message_id,)
        ) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None


async def update_suggestion_status(message_id: int, status: str) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE suggestions SET status=? WHERE message_id=?", (status, message_id)
        )
        await db.commit()


# ── threads ───────────────────────────────────────────────────────────────────

async def add_thread(thread_id: int, slug: str, work_id: str,
                     author: str, title: str) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO threads VALUES (?,?,?,?,?,NULL,NULL,?,?)",
            (thread_id, slug, work_id, author, title, "generating", _now()),
        )
        await db.commit()


async def get_thread(thread_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM threads WHERE thread_id=?", (thread_id,)
        ) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None


async def get_thread_by_slug(slug: str) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM threads WHERE slug=? ORDER BY created_at DESC LIMIT 1", (slug,)
        ) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None


async def update_thread(thread_id: int, **kwargs) -> None:
    if not kwargs:
        return
    cols = ", ".join(f"{k}=?" for k in kwargs)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            f"UPDATE threads SET {cols} WHERE thread_id=?",
            (*kwargs.values(), thread_id),
        )
        await db.commit()


async def list_threads(limit: int = 10) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM threads ORDER BY created_at DESC LIMIT ?", (limit,)
        ) as cur:
            rows = await cur.fetchall()
            return [dict(r) for r in rows]


# ── adopted_works ─────────────────────────────────────────────────────────────

async def mark_adopted(work_id: str) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO adopted_works VALUES (?,?)", (work_id, _now())
        )
        await db.commit()


async def is_adopted(work_id: str) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT 1 FROM adopted_works WHERE work_id=?", (work_id,)
        ) as cur:
            return await cur.fetchone() is not None


async def recently_suggested_ids(limit: int = 30) -> set[str]:
    """直近 N 件の提案作品 ID（再提案防止用）"""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT work_id FROM suggestions ORDER BY created_at DESC LIMIT ?", (limit,)
        ) as cur:
            rows = await cur.fetchall()
            return {r[0] for r in rows}

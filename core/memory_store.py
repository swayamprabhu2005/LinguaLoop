from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiosqlite
import asyncpg


def utc_now() -> datetime:
    """Return current UTC datetime."""
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")


class MemoryStore:
    """Persistent store supporting Neon Postgres (DATABASE_URL) or local SQLite + JSON/MD."""

    def __init__(
        self, data_dir: Path, prompts_dir: Path, database_url: str = ""
    ) -> None:
        self.data_dir = Path(data_dir)
        self.prompts_dir = Path(prompts_dir)
        self.database_url = database_url.strip()
        self.use_postgres = self.database_url.startswith(
            ("postgresql://", "postgres://")
        )
        self.db_path = self.data_dir / "lingualoop.db"
        self.users_dir = self.data_dir / "users"
        self._pg_pool: asyncpg.Pool | None = None
        self._onboarded_cache: set[str] = set()

    async def _get_pg_pool(self) -> asyncpg.Pool:
        if self._pg_pool is None:
            self._pg_pool = await asyncpg.create_pool(
                dsn=self.database_url, min_size=1, max_size=5
            )
        return self._pg_pool

    async def close(self) -> None:
        if self._pg_pool is not None:
            await self._pg_pool.close()
            self._pg_pool = None

    async def init(self) -> None:
        """Create schema in Neon Postgres or local SQLite + directories."""
        if self.use_postgres:
            pool = await self._get_pg_pool()
            async with pool.acquire() as conn:
                await conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS messages (
                        id SERIAL PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        role TEXT NOT NULL,
                        modality TEXT NOT NULL,
                        content TEXT NOT NULL,
                        created_at_utc TEXT NOT NULL
                    )
                    """
                )
                await conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_messages_user_id
                    ON messages (user_id, id)
                    """
                )
                await conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS user_state (
                        user_id TEXT PRIMARY KEY,
                        turns_since_reflection INTEGER NOT NULL DEFAULT 0,
                        last_user_msg_utc TEXT,
                        last_reflection_utc TEXT,
                        onboarding_step TEXT NOT NULL DEFAULT 'idle',
                        onboarding_draft_json TEXT NOT NULL DEFAULT '{}',
                        daily_nudges_sent INTEGER NOT NULL DEFAULT 0,
                        last_nudge_date TEXT NOT NULL DEFAULT ''
                    )
                    """
                )
                await conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS user_data (
                        user_id TEXT PRIMARY KEY,
                        learner_profile_json TEXT NOT NULL DEFAULT '{}',
                        weakness_graph_json TEXT NOT NULL DEFAULT '{"grammar_targets": [], "vocab_targets": []}',
                        teaching_playbook_md TEXT NOT NULL DEFAULT ''
                    )
                    """
                )
                rows = await conn.fetch("SELECT user_id FROM user_data")
                self._onboarded_cache = {r["user_id"] for r in rows}
            return

        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.users_dir.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    modality TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at_utc TEXT NOT NULL
                )
                """
            )
            await db.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_messages_user_id
                ON messages (user_id, id)
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS user_state (
                    user_id TEXT PRIMARY KEY,
                    turns_since_reflection INTEGER NOT NULL DEFAULT 0,
                    last_user_msg_utc TEXT,
                    last_reflection_utc TEXT,
                    onboarding_step TEXT NOT NULL DEFAULT 'idle',
                    onboarding_draft_json TEXT NOT NULL DEFAULT '{}',
                    daily_nudges_sent INTEGER NOT NULL DEFAULT 0,
                    last_nudge_date TEXT NOT NULL DEFAULT ''
                )
                """
            )
            await db.commit()

    def _user_dir(self, user_id: str) -> Path:
        safe_id = "".join(c for c in str(user_id) if c.isalnum() or c in ("_", "-"))
        return self.users_dir / safe_id

    def is_onboarded(self, user_id: str) -> bool:
        """Return True if the user has completed onboarding and has a profile."""
        if self.use_postgres:
            return user_id in self._onboarded_cache
        return (self._user_dir(user_id) / "learner_profile.json").exists()

    async def initialize_user_files(
        self, user_id: str, profile: dict[str, Any]
    ) -> None:
        """Create per-user profile, empty weakness graph, and seed playbook."""
        seed_path = self.prompts_dir / "initial_playbook.md"
        seed_text = (
            seed_path.read_text(encoding="utf-8")
            if seed_path.exists()
            else "# Personalized Teaching Playbook (v1 - Initial Seed)\n"
        )
        empty_graph: dict[str, Any] = {"grammar_targets": [], "vocab_targets": []}

        if self.use_postgres:
            pool = await self._get_pg_pool()
            async with pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO user_data (user_id, learner_profile_json, weakness_graph_json, teaching_playbook_md)
                    VALUES ($1, $2, $3, $4)
                    ON CONFLICT (user_id) DO UPDATE SET
                        learner_profile_json = EXCLUDED.learner_profile_json,
                        weakness_graph_json = EXCLUDED.weakness_graph_json,
                        teaching_playbook_md = EXCLUDED.teaching_playbook_md
                    """,
                    user_id,
                    json.dumps(profile, indent=2, ensure_ascii=False),
                    json.dumps(empty_graph, indent=2, ensure_ascii=False),
                    seed_text.strip() + "\n",
                )
            self._onboarded_cache.add(user_id)
        else:
            udir = self._user_dir(user_id)
            udir.mkdir(parents=True, exist_ok=True)
            await self.save_learner_profile(user_id, profile)
            await self.save_weakness_graph(user_id, empty_graph)
            await self.save_playbook(user_id, seed_text)

        await self.update_user_state(
            user_id,
            onboarding_step="completed",
            onboarding_draft_json="{}",
            turns_since_reflection=0,
        )

    async def load_learner_profile(self, user_id: str) -> dict[str, Any]:
        if self.use_postgres:
            pool = await self._get_pg_pool()
            async with pool.acquire() as conn:
                row = await conn.fetchrow(
                    "SELECT learner_profile_json FROM user_data WHERE user_id = $1",
                    user_id,
                )
            return json.loads(row["learner_profile_json"]) if row else {}

        path = self._user_dir(user_id) / "learner_profile.json"
        if not path.exists():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))

    async def save_learner_profile(
        self, user_id: str, profile: dict[str, Any]
    ) -> None:
        payload = json.dumps(profile, indent=2, ensure_ascii=False)
        if self.use_postgres:
            pool = await self._get_pg_pool()
            async with pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO user_data (user_id, learner_profile_json)
                    VALUES ($1, $2)
                    ON CONFLICT (user_id) DO UPDATE SET learner_profile_json = EXCLUDED.learner_profile_json
                    """,
                    user_id,
                    payload,
                )
            self._onboarded_cache.add(user_id)
            return

        udir = self._user_dir(user_id)
        udir.mkdir(parents=True, exist_ok=True)
        (udir / "learner_profile.json").write_text(payload, encoding="utf-8")

    async def load_weakness_graph(self, user_id: str) -> dict[str, Any]:
        if self.use_postgres:
            pool = await self._get_pg_pool()
            async with pool.acquire() as conn:
                row = await conn.fetchrow(
                    "SELECT weakness_graph_json FROM user_data WHERE user_id = $1",
                    user_id,
                )
            return (
                json.loads(row["weakness_graph_json"])
                if row
                else {"grammar_targets": [], "vocab_targets": []}
            )

        path = self._user_dir(user_id) / "weakness_graph.json"
        if not path.exists():
            return {"grammar_targets": [], "vocab_targets": []}
        return json.loads(path.read_text(encoding="utf-8"))

    async def save_weakness_graph(
        self, user_id: str, graph: dict[str, Any]
    ) -> None:
        payload = json.dumps(graph, indent=2, ensure_ascii=False)
        if self.use_postgres:
            pool = await self._get_pg_pool()
            async with pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO user_data (user_id, weakness_graph_json)
                    VALUES ($1, $2)
                    ON CONFLICT (user_id) DO UPDATE SET weakness_graph_json = EXCLUDED.weakness_graph_json
                    """,
                    user_id,
                    payload,
                )
            return

        udir = self._user_dir(user_id)
        udir.mkdir(parents=True, exist_ok=True)
        (udir / "weakness_graph.json").write_text(payload, encoding="utf-8")

    async def load_playbook(self, user_id: str) -> str:
        if self.use_postgres:
            pool = await self._get_pg_pool()
            async with pool.acquire() as conn:
                row = await conn.fetchrow(
                    "SELECT teaching_playbook_md FROM user_data WHERE user_id = $1",
                    user_id,
                )
            return row["teaching_playbook_md"] if row else ""

        path = self._user_dir(user_id) / "teaching_playbook.md"
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8")

    async def save_playbook(self, user_id: str, markdown_text: str) -> None:
        cleaned = markdown_text.strip() + "\n"
        if self.use_postgres:
            pool = await self._get_pg_pool()
            async with pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO user_data (user_id, teaching_playbook_md)
                    VALUES ($1, $2)
                    ON CONFLICT (user_id) DO UPDATE SET teaching_playbook_md = EXCLUDED.teaching_playbook_md
                    """,
                    user_id,
                    cleaned,
                )
            return

        udir = self._user_dir(user_id)
        udir.mkdir(parents=True, exist_ok=True)
        (udir / "teaching_playbook.md").write_text(cleaned, encoding="utf-8")

    async def append_message(
        self, user_id: str, role: str, modality: str, content: str
    ) -> None:
        now = utc_now_iso()
        if self.use_postgres:
            pool = await self._get_pg_pool()
            async with pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO messages (user_id, role, modality, content, created_at_utc)
                    VALUES ($1, $2, $3, $4, $5)
                    """,
                    user_id,
                    role,
                    modality,
                    content,
                    now,
                )
            return

        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO messages (user_id, role, modality, content, created_at_utc)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, role, modality, content, now),
            )
            await db.commit()

    async def get_recent_messages(
        self, user_id: str, limit: int = 10
    ) -> list[dict[str, str]]:
        if self.use_postgres:
            pool = await self._get_pg_pool()
            async with pool.acquire() as conn:
                rows = await conn.fetch(
                    """
                    SELECT role, modality, content, created_at_utc
                    FROM messages
                    WHERE user_id = $1
                    ORDER BY id DESC
                    LIMIT $2
                    """,
                    user_id,
                    limit,
                )
            return [dict(r) for r in reversed(rows)]

        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """
                SELECT role, modality, content, created_at_utc
                FROM messages
                WHERE user_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (user_id, limit),
            )
            rows = await cursor.fetchall()
        return [dict(r) for r in reversed(rows)]

    async def get_user_state(self, user_id: str) -> dict[str, Any]:
        if self.use_postgres:
            pool = await self._get_pg_pool()
            async with pool.acquire() as conn:
                row = await conn.fetchrow(
                    "SELECT * FROM user_state WHERE user_id = $1", user_id
                )
                if row is None:
                    await conn.execute(
                        "INSERT INTO user_state (user_id) VALUES ($1) ON CONFLICT DO NOTHING",
                        user_id,
                    )
                    return {
                        "user_id": user_id,
                        "turns_since_reflection": 0,
                        "last_user_msg_utc": None,
                        "last_reflection_utc": None,
                        "onboarding_step": "idle",
                        "onboarding_draft_json": "{}",
                        "daily_nudges_sent": 0,
                        "last_nudge_date": "",
                    }
                return dict(row)

        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM user_state WHERE user_id = ?", (user_id,)
            )
            row = await cursor.fetchone()
            if row is None:
                await db.execute(
                    "INSERT INTO user_state (user_id) VALUES (?)", (user_id,)
                )
                await db.commit()
                return {
                    "user_id": user_id,
                    "turns_since_reflection": 0,
                    "last_user_msg_utc": None,
                    "last_reflection_utc": None,
                    "onboarding_step": "idle",
                    "onboarding_draft_json": "{}",
                    "daily_nudges_sent": 0,
                    "last_nudge_date": "",
                }
            return dict(row)

    async def update_user_state(self, user_id: str, **kwargs: Any) -> None:
        if not kwargs:
            return
        await self.get_user_state(user_id)
        allowed = {
            "turns_since_reflection",
            "last_user_msg_utc",
            "last_reflection_utc",
            "onboarding_step",
            "onboarding_draft_json",
            "daily_nudges_sent",
            "last_nudge_date",
        }
        fields = [k for k in kwargs if k in allowed]
        if not fields:
            return

        if self.use_postgres:
            assignments = ", ".join(
                f"{f} = ${idx + 1}" for idx, f in enumerate(fields)
            )
            values = [kwargs[f] for f in fields] + [user_id]
            pool = await self._get_pg_pool()
            async with pool.acquire() as conn:
                await conn.execute(
                    f"UPDATE user_state SET {assignments} WHERE user_id = ${len(values)}",
                    *values,
                )
            return

        assignments = ", ".join(f"{f} = ?" for f in fields)
        values = [kwargs[f] for f in fields] + [user_id]
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                f"UPDATE user_state SET {assignments} WHERE user_id = ?",
                values,
            )
            await db.commit()

    def list_onboarded_users(self) -> list[str]:
        """Return user_ids for all onboarded users."""
        if self.use_postgres:
            return sorted(self._onboarded_cache)
        if not self.users_dir.exists():
            return []
        return [
            p.name
            for p in self.users_dir.iterdir()
            if p.is_dir() and (p / "learner_profile.json").exists()
        ]

    async def can_send_nudge_today(
        self, user_id: str, max_daily_nudges: int
    ) -> bool:
        state = await self.get_user_state(user_id)
        today = utc_now().strftime("%Y-%m-%d")
        if state["last_nudge_date"] != today:
            return max_daily_nudges > 0
        return int(state["daily_nudges_sent"]) < max_daily_nudges

    async def record_nudge_sent(self, user_id: str) -> None:
        state = await self.get_user_state(user_id)
        today = utc_now().strftime("%Y-%m-%d")
        count = (
            int(state["daily_nudges_sent"]) + 1
            if state["last_nudge_date"] == today
            else 1
        )
        await self.update_user_state(
            user_id,
            daily_nudges_sent=count,
            last_nudge_date=today,
        )

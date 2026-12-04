"""Async SQLite persistence (WAL mode) for sessions, memory, reminders, and confirmations."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiosqlite


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(slots=True)
class SessionState:
    chat_id: int
    last_interaction_id: str | None
    turn_count: int
    last_activity_at: str
    last_model: str | None = None


@dataclass(slots=True)
class ConversationMessage:
    id: int
    chat_id: int
    role: str
    content: str
    created_at: str


@dataclass(slots=True)
class ReminderRecord:
    id: int
    chat_id: int
    text: str
    due_at: str
    recurrence: str | None
    status: str
    created_at: str
    fired_at: str | None


@dataclass(slots=True)
class PendingActionRecord:
    token: str
    chat_id: int
    tool_name: str
    arguments: dict[str, Any]
    summary: str
    status: str
    created_at: str
    expires_at: str


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS session_state (
    chat_id INTEGER PRIMARY KEY,
    last_interaction_id TEXT,
    turn_count INTEGER NOT NULL DEFAULT 0,
    last_activity_at TEXT NOT NULL,
    last_model TEXT
);

CREATE TABLE IF NOT EXISTS user_preferences (
    chat_id INTEGER PRIMARY KEY,
    selected_model TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversation_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_conv_chat_id
    ON conversation_messages (chat_id, id DESC);

CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    text TEXT NOT NULL,
    due_at TEXT NOT NULL,
    recurrence TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    fired_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_reminders_status_due
    ON reminders (status, due_at);

CREATE TABLE IF NOT EXISTS pending_actions (
    token TEXT PRIMARY KEY,
    chat_id INTEGER NOT NULL,
    tool_name TEXT NOT NULL,
    arguments_json TEXT NOT NULL,
    summary TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS usage_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_usage_logs_ts
    ON usage_logs (timestamp);
"""


class Database:
    """Async SQLite manager configured for durability on low-memory VMs."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self._conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        """Open connection, enable WAL mode, and ensure schema exists."""
        if str(self.db_path) != ":memory:":
            parent = self.db_path.parent
            parent.mkdir(parents=True, exist_ok=True)
            if os.name == "posix":
                try:
                    os.chmod(parent, 0o700)
                except OSError:
                    pass

        self._conn = await aiosqlite.connect(str(self.db_path))
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL;")
        await self._conn.execute("PRAGMA synchronous=NORMAL;")
        await self._conn.execute("PRAGMA busy_timeout=5000;")
        await self._conn.execute("PRAGMA foreign_keys=ON;")
        await self._conn.executescript(SCHEMA_SQL)
        await self._ensure_session_last_model_column()
        await self._conn.commit()

    async def _ensure_session_last_model_column(self) -> None:
        """Idempotently add last_model to pre-existing session_state tables."""
        cursor = await self.conn.execute("PRAGMA table_info(session_state)")
        columns = {row["name"] for row in await cursor.fetchall()}
        if "last_model" not in columns:
            await self.conn.execute("ALTER TABLE session_state ADD COLUMN last_model TEXT")

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not connected.")
        return self._conn

    # ------------------------------------------------------------------
    # Session state & conversational memory
    # ------------------------------------------------------------------

    async def get_session(self, chat_id: int) -> SessionState | None:
        cursor = await self.conn.execute(
            "SELECT chat_id, last_interaction_id, turn_count, last_activity_at, last_model "
            "FROM session_state WHERE chat_id = ?",
            (chat_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return SessionState(
            chat_id=row["chat_id"],
            last_interaction_id=row["last_interaction_id"],
            turn_count=row["turn_count"],
            last_activity_at=row["last_activity_at"],
            last_model=row["last_model"],
        )

    async def update_session(
        self,
        chat_id: int,
        last_interaction_id: str | None,
        turn_count: int,
        last_activity_at: str | None = None,
        last_model: str | None = None,
    ) -> None:
        ts = last_activity_at or _utc_now_iso()
        await self.conn.execute(
            """
            INSERT INTO session_state
                (chat_id, last_interaction_id, turn_count, last_activity_at, last_model)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                last_interaction_id = excluded.last_interaction_id,
                turn_count = excluded.turn_count,
                last_activity_at = excluded.last_activity_at,
                last_model = excluded.last_model
            """,
            (chat_id, last_interaction_id, turn_count, ts, last_model),
        )
        await self.conn.commit()

    async def get_preferred_model(self, chat_id: int) -> str | None:
        cursor = await self.conn.execute(
            "SELECT selected_model FROM user_preferences WHERE chat_id = ?",
            (chat_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return row["selected_model"]

    async def set_preferred_model(self, chat_id: int, model: str | None) -> None:
        if model is None:
            await self.conn.execute(
                "DELETE FROM user_preferences WHERE chat_id = ?", (chat_id,)
            )
        else:
            await self.conn.execute(
                """
                INSERT INTO user_preferences (chat_id, selected_model, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    selected_model = excluded.selected_model,
                    updated_at = excluded.updated_at
                """,
                (chat_id, model, _utc_now_iso()),
            )
        await self.conn.commit()

    async def reset_session(self, chat_id: int, clear_history: bool = True) -> None:
        await self.conn.execute("DELETE FROM session_state WHERE chat_id = ?", (chat_id,))
        if clear_history:
            await self.conn.execute(
                "DELETE FROM conversation_messages WHERE chat_id = ?", (chat_id,)
            )
        await self.conn.commit()

    async def add_message(
        self,
        chat_id: int,
        role: str,
        content: str,
        max_messages: int = 12,
    ) -> None:
        """Append a text-only message and prune older rows beyond max_messages."""
        trimmed = content.strip()[:4000]
        if not trimmed:
            return
        await self.conn.execute(
            "INSERT INTO conversation_messages (chat_id, role, content, created_at) "
            "VALUES (?, ?, ?, ?)",
            (chat_id, role, trimmed, _utc_now_iso()),
        )
        await self.conn.execute(
            """
            DELETE FROM conversation_messages
            WHERE chat_id = ?
              AND id NOT IN (
                  SELECT id FROM conversation_messages
                  WHERE chat_id = ?
                  ORDER BY id DESC
                  LIMIT ?
              )
            """,
            (chat_id, chat_id, max_messages),
        )
        await self.conn.commit()

    async def get_recent_messages(
        self, chat_id: int, limit: int = 12
    ) -> list[ConversationMessage]:
        cursor = await self.conn.execute(
            """
            SELECT id, chat_id, role, content, created_at
            FROM conversation_messages
            WHERE chat_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (chat_id, limit),
        )
        rows = await cursor.fetchall()
        messages = [
            ConversationMessage(
                id=row["id"],
                chat_id=row["chat_id"],
                role=row["role"],
                content=row["content"],
                created_at=row["created_at"],
            )
            for row in rows
        ]
        messages.reverse()
        return messages

    # ------------------------------------------------------------------
    # Reminders
    # ------------------------------------------------------------------

    async def create_reminder(
        self,
        chat_id: int,
        text: str,
        due_at: str,
        recurrence: str | None = None,
    ) -> ReminderRecord:
        now_iso = _utc_now_iso()
        cursor = await self.conn.execute(
            """
            INSERT INTO reminders (chat_id, text, due_at, recurrence, status, created_at)
            VALUES (?, ?, ?, ?, 'pending', ?)
            """,
            (chat_id, text.strip(), due_at, recurrence, now_iso),
        )
        await self.conn.commit()
        reminder_id = cursor.lastrowid
        assert reminder_id is not None
        rec = await self.get_reminder(reminder_id)
        assert rec is not None
        return rec

    async def get_reminder(self, reminder_id: int) -> ReminderRecord | None:
        cursor = await self.conn.execute(
            "SELECT * FROM reminders WHERE id = ?", (reminder_id,)
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return self._row_to_reminder(row)

    async def list_reminders(
        self, chat_id: int | None = None, status: str = "pending"
    ) -> list[ReminderRecord]:
        if chat_id is None:
            cursor = await self.conn.execute(
                "SELECT * FROM reminders WHERE status = ? ORDER BY due_at ASC",
                (status,),
            )
        else:
            cursor = await self.conn.execute(
                "SELECT * FROM reminders WHERE chat_id = ? AND status = ? ORDER BY due_at ASC",
                (chat_id, status),
            )
        rows = await cursor.fetchall()
        return [self._row_to_reminder(row) for row in rows]

    async def update_reminder_status(
        self,
        reminder_id: int,
        status: str,
        fired_at: str | None = None,
        chat_id: int | None = None,
    ) -> bool:
        if chat_id is None:
            cursor = await self.conn.execute(
                "UPDATE reminders SET status = ?, fired_at = COALESCE(?, fired_at) WHERE id = ?",
                (status, fired_at, reminder_id),
            )
        else:
            cursor = await self.conn.execute(
                "UPDATE reminders SET status = ?, fired_at = COALESCE(?, fired_at) "
                "WHERE id = ? AND chat_id = ?",
                (status, fired_at, reminder_id, chat_id),
            )
        await self.conn.commit()
        return cursor.rowcount > 0

    async def reschedule_reminder(
        self, reminder_id: int, next_due_at: str, fired_at: str | None = None
    ) -> bool:
        cursor = await self.conn.execute(
            "UPDATE reminders SET due_at = ?, fired_at = COALESCE(?, fired_at), status = 'pending' "
            "WHERE id = ?",
            (next_due_at, fired_at, reminder_id),
        )
        await self.conn.commit()
        return cursor.rowcount > 0

    @staticmethod
    def _row_to_reminder(row: aiosqlite.Row) -> ReminderRecord:
        return ReminderRecord(
            id=row["id"],
            chat_id=row["chat_id"],
            text=row["text"],
            due_at=row["due_at"],
            recurrence=row["recurrence"],
            status=row["status"],
            created_at=row["created_at"],
            fired_at=row["fired_at"],
        )

    # ------------------------------------------------------------------
    # Tier 2 pending confirmation actions
    # ------------------------------------------------------------------

    async def create_pending_action(
        self,
        token: str,
        chat_id: int,
        tool_name: str,
        arguments: dict[str, Any],
        summary: str,
        expires_at: str,
    ) -> None:
        await self.conn.execute(
            """
            INSERT INTO pending_actions
                (token, chat_id, tool_name, arguments_json, summary, status, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)
            """,
            (
                token,
                chat_id,
                tool_name,
                json.dumps(arguments, ensure_ascii=False),
                summary,
                _utc_now_iso(),
                expires_at,
            ),
        )
        await self.conn.commit()

    async def consume_pending_action(
        self, token: str, chat_id: int, now_iso: str | None = None
    ) -> tuple[str, PendingActionRecord | None]:
        """Atomically claim a single-use pending action if valid and unexpired."""
        now = now_iso or _utc_now_iso()
        cursor = await self.conn.execute(
            "SELECT * FROM pending_actions WHERE token = ? AND chat_id = ?",
            (token, chat_id),
        )
        row = await cursor.fetchone()
        if row is None:
            return "not_found", None
        if row["status"] != "pending":
            return "already_used", None
        if row["expires_at"] <= now:
            await self.conn.execute(
                "UPDATE pending_actions SET status = 'expired' "
                "WHERE token = ? AND status = 'pending'",
                (token,),
            )
            await self.conn.commit()
            return "expired", None

        upd = await self.conn.execute(
            "UPDATE pending_actions SET status = 'executed' "
            "WHERE token = ? AND chat_id = ? AND status = 'pending' AND expires_at > ?",
            (token, chat_id, now),
        )
        await self.conn.commit()
        if upd.rowcount != 1:
            return "already_used", None

        return "ok", PendingActionRecord(
            token=row["token"],
            chat_id=row["chat_id"],
            tool_name=row["tool_name"],
            arguments=json.loads(row["arguments_json"]),
            summary=row["summary"],
            status="executed",
            created_at=row["created_at"],
            expires_at=row["expires_at"],
        )

    async def cancel_pending_action(self, token: str, chat_id: int) -> bool:
        cursor = await self.conn.execute(
            "UPDATE pending_actions SET status = 'cancelled' "
            "WHERE token = ? AND chat_id = ? AND status = 'pending'",
            (token, chat_id),
        )
        await self.conn.commit()
        return cursor.rowcount > 0

    # ------------------------------------------------------------------
    # Long-term memory (user_facts)
    # ------------------------------------------------------------------

    async def upsert_fact(self, key: str, value: str) -> None:
        norm_key = key.strip().lower()[:80]
        clean_val = value.strip()[:500]
        if not norm_key or not clean_val:
            raise ValueError("Both key and value must be non-empty.")
        await self.conn.execute(
            """
            INSERT INTO user_facts (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (norm_key, clean_val, _utc_now_iso()),
        )
        await self.conn.commit()

    async def delete_fact(self, key: str) -> bool:
        norm_key = key.strip().lower()
        cursor = await self.conn.execute(
            "DELETE FROM user_facts WHERE key = ?",
            (norm_key,),
        )
        await self.conn.commit()
        return cursor.rowcount > 0

    async def list_facts(self) -> list[tuple[str, str]]:
        cursor = await self.conn.execute(
            "SELECT key, value FROM user_facts ORDER BY key ASC"
        )
        rows = await cursor.fetchall()
        return [(row["key"], row["value"]) for row in rows]

    # ------------------------------------------------------------------
    # Token usage observability (usage_logs)
    # ------------------------------------------------------------------

    async def log_usage(
        self,
        model: str,
        prompt_tokens: int,
        output_tokens: int,
        cached_tokens: int = 0,
        total_tokens: int | None = None,
        timestamp: str | None = None,
    ) -> None:
        ts = timestamp or _utc_now_iso()
        total = (
            total_tokens
            if total_tokens is not None
            else (max(0, prompt_tokens) + max(0, output_tokens))
        )
        await self.conn.execute(
            """
            INSERT INTO usage_logs
                (timestamp, model, prompt_tokens, output_tokens, cached_tokens, total_tokens)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                ts,
                model,
                max(0, prompt_tokens),
                max(0, output_tokens),
                max(0, cached_tokens),
                max(0, total),
            ),
        )
        await self.conn.commit()

    async def get_usage_summary(self, since_iso: str) -> list[dict[str, Any]]:
        cursor = await self.conn.execute(
            """
            SELECT
                model,
                COUNT(*) AS calls,
                COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                COALESCE(SUM(output_tokens), 0) AS output_tokens,
                COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                COALESCE(SUM(total_tokens), 0) AS total_tokens
            FROM usage_logs
            WHERE timestamp >= ?
            GROUP BY model
            ORDER BY total_tokens DESC
            """,
            (since_iso,),
        )
        rows = await cursor.fetchall()
        return [
            {
                "model": row["model"],
                "calls": row["calls"],
                "prompt_tokens": row["prompt_tokens"],
                "output_tokens": row["output_tokens"],
                "cached_tokens": row["cached_tokens"],
                "total_tokens": row["total_tokens"],
            }
            for row in rows
        ]

    async def get_total_tokens_since(self, since_iso: str) -> int:
        cursor = await self.conn.execute(
            "SELECT COALESCE(SUM(total_tokens), 0) AS total FROM usage_logs WHERE timestamp >= ?",
            (since_iso,),
        )
        row = await cursor.fetchone()
        return int(row["total"]) if row is not None else 0

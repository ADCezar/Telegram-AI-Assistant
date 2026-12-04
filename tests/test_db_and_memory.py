"""Unit tests for SQLite WAL persistence, memory window, reminders, and confirmations."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import aiosqlite

from core.db import Database


async def test_session_and_memory_sliding_window(sample_settings) -> None:
    db = Database(sample_settings.db_path)
    await db.connect()
    try:
        await db.update_session(chat_id=10, last_interaction_id="int_1", turn_count=2)
        session = await db.get_session(10)
        assert session is not None
        assert session.last_interaction_id == "int_1"
        assert session.turn_count == 2

        for idx in range(15):
            await db.add_message(10, "user", f"msg-{idx}", max_messages=12)

        msgs = await db.get_recent_messages(10, limit=12)
        assert len(msgs) == 12
        assert msgs[0].content == "msg-3"
        assert msgs[-1].content == "msg-14"

        await db.reset_session(10, clear_history=True)
        assert await db.get_session(10) is None
        assert await db.get_recent_messages(10) == []
    finally:
        await db.close()


async def test_reminders_crud_and_reschedule(sample_settings) -> None:
    db = Database(sample_settings.db_path)
    await db.connect()
    try:
        rem = await db.create_reminder(
            chat_id=10,
            text="Submit lab report",
            due_at="2026-12-01T09:00:00+02:00",
            recurrence="daily",
        )
        assert rem.status == "pending"

        pending = await db.list_reminders(chat_id=10, status="pending")
        assert len(pending) == 1
        assert pending[0].text == "Submit lab report"

        await db.reschedule_reminder(
            rem.id, "2026-12-02T09:00:00+02:00", fired_at="2026-12-01T09:00:00Z"
        )
        updated = await db.get_reminder(rem.id)
        assert updated is not None
        assert updated.due_at == "2026-12-02T09:00:00+02:00"

        await db.update_reminder_status(rem.id, status="cancelled")
        assert await db.list_reminders(chat_id=10, status="pending") == []
    finally:
        await db.close()


async def test_pending_actions_single_use_and_expiry(sample_settings) -> None:
    db = Database(sample_settings.db_path)
    await db.connect()
    try:
        future = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        await db.create_pending_action(
            token="tok1",
            chat_id=10,
            tool_name="delete_obsidian_note",
            arguments={"path": "00_Inbox/test.md"},
            summary="Delete test.md",
            expires_at=future,
        )
        status, rec = await db.consume_pending_action("tok1", chat_id=10)
        assert status == "ok"
        assert rec is not None
        assert rec.arguments["path"] == "00_Inbox/test.md"

        status2, rec2 = await db.consume_pending_action("tok1", chat_id=10)
        assert status2 == "already_used"
        assert rec2 is None

        past = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
        await db.create_pending_action(
            token="tok_exp",
            chat_id=10,
            tool_name="delete_obsidian_note",
            arguments={"path": "00_Inbox/old.md"},
            summary="Delete old.md",
            expires_at=past,
        )
        status3, _ = await db.consume_pending_action("tok_exp", chat_id=10)
        assert status3 == "expired"
    finally:
        await db.close()


async def test_user_model_preference_and_schema_migration(tmp_path) -> None:
    legacy_db = tmp_path / "legacy.db"
    async with aiosqlite.connect(str(legacy_db)) as conn:
        await conn.execute(
            """
            CREATE TABLE session_state (
                chat_id INTEGER PRIMARY KEY,
                last_interaction_id TEXT,
                turn_count INTEGER NOT NULL DEFAULT 0,
                last_activity_at TEXT NOT NULL
            )
            """
        )
        await conn.execute(
            "INSERT INTO session_state "
            "(chat_id, last_interaction_id, turn_count, last_activity_at) "
            "VALUES (7, 'old_int', 2, '2026-11-29T20:00:00+00:00')"
        )
        await conn.commit()

    db = Database(legacy_db)
    await db.connect()
    try:
        migrated = await db.get_session(7)
        assert migrated is not None
        assert migrated.last_model is None

        assert await db.get_preferred_model(7) is None
        await db.set_preferred_model(7, "gemini-4-neon")
        assert await db.get_preferred_model(7) == "gemini-4-neon"
        await db.set_preferred_model(7, None)
        assert await db.get_preferred_model(7) is None
    finally:
        await db.close()

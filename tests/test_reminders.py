"""Unit tests for persistent reminders and JobQueue rehydration."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import httpx

from core.db import Database
from core.media import TurnMediaContext
from core.registry import ToolContext, ToolRegistry
from tools.reminders import register_reminder_tools, rehydrate_reminders


class FakeJob:
    def __init__(self, name: str) -> None:
        self.name = name
        self.removed = False

    def schedule_removal(self) -> None:
        self.removed = True


class FakeJobQueue:
    def __init__(self) -> None:
        self.once_calls: list[dict] = []
        self.daily_calls: list[dict] = []
        self.jobs: list[FakeJob] = []

    def get_jobs_by_name(self, name: str) -> list[FakeJob]:
        return [j for j in self.jobs if j.name == name and not j.removed]

    def run_once(self, callback, when, chat_id, name, data=None):
        self.once_calls.append(
            {"callback": callback, "when": when, "chat_id": chat_id, "name": name, "data": data}
        )
        self.jobs.append(FakeJob(name))

    def run_daily(self, callback, time, chat_id, name):
        self.daily_calls.append(
            {"callback": callback, "time": time, "chat_id": chat_id, "name": name}
        )
        self.jobs.append(FakeJob(name))


async def test_reminder_tools_create_list_cancel(sample_settings) -> None:
    registry = ToolRegistry()
    register_reminder_tools(registry)
    create_spec = registry.get("create_reminder")
    list_spec = registry.get("list_reminders")
    cancel_spec = registry.get("cancel_reminder")
    assert create_spec and list_spec and cancel_spec

    db = Database(sample_settings.db_path)
    await db.connect()
    jq = FakeJobQueue()
    try:
        async with httpx.AsyncClient() as http_client:
            ctx = ToolContext(
                chat_id=999001,
                db=db,
                settings=sample_settings,
                http_client=http_client,
                media=TurnMediaContext(),
                job_queue=jq,  # type: ignore[arg-type]
            )
            future_iso = (datetime.now(sample_settings.tz) + timedelta(hours=2)).isoformat()
            created = await create_spec.handler(
                {"text": "Call mentor", "due_at": future_iso}, ctx
            )
            assert created["ok"] is True
            assert len(jq.once_calls) == 1

            listed = await list_spec.handler({}, ctx)
            assert len(listed["reminders"]) == 1
            assert listed["reminders"][0]["text"] == "Call mentor"

            cancelled = await cancel_spec.handler({"reminder_id": created["reminder_id"]}, ctx)
            assert cancelled["ok"] is True
            assert jq.jobs[0].removed is True
    finally:
        await db.close()


async def test_rehydrate_reminders_handles_overdue_and_daily_digest(sample_settings) -> None:
    db = Database(sample_settings.db_path)
    await db.connect()
    try:
        past_iso = (datetime.now(sample_settings.tz) - timedelta(minutes=15)).isoformat()
        await db.create_reminder(chat_id=999001, text="Missed task", due_at=past_iso)

        jq = FakeJobQueue()
        fake_app = SimpleNamespace(job_queue=jq)
        await rehydrate_reminders(fake_app, db, sample_settings)  # type: ignore[arg-type]

        assert len(jq.once_calls) == 1
        assert jq.once_calls[0]["when"] == 2
        assert jq.once_calls[0]["data"]["overdue"] is True
        assert len(jq.daily_calls) == 1
        assert jq.daily_calls[0]["time"].hour == 8
        assert jq.daily_calls[0]["time"].minute == 0
    finally:
        await db.close()

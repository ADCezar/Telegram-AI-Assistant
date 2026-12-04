"""Unit tests for Google Workspace tools, OAuth graceful degradation, and Morning Digest."""

from __future__ import annotations

import base64
from datetime import datetime
from email import message_from_bytes
from email.policy import default as default_email_policy
from types import SimpleNamespace

import httpx
import pytest
from google.auth.exceptions import RefreshError

from core.agent import AgentRunner
from core.confirmations import ConfirmationManager
from core.db import Database
from core.media import TurnMediaContext
from core.registry import ToolContext, ToolRegistry
from tools.google_workspace import register_google_workspace_tools
from tools.reminders import send_morning_digest


class _Exec:
    def __init__(self, payload):
        self._payload = payload

    def execute(self):
        return self._payload


class FakeCalendarService:
    def __init__(self) -> None:
        self.deleted_ids: list[str] = []
        self.created_bodies: list[dict] = []
        self.patched_calls: list[tuple[str, dict]] = []

    def events(self):
        parent = self

        class _Events:
            def list(self, **kwargs):
                return _Exec(
                    {
                        "items": [
                            {
                                "id": "ev_1",
                                "summary": "Systems Engineering Lecture",
                                "start": {"dateTime": "2026-11-30T10:00:00+02:00"},
                                "end": {"dateTime": "2026-11-30T12:00:00+02:00"},
                                "location": "Room 105",
                            }
                        ]
                    }
                )

            def insert(self, **kwargs):
                parent.created_bodies.append(kwargs["body"])
                return _Exec(
                    {
                        "id": "ev_new",
                        "summary": kwargs["body"]["summary"],
                        "start": kwargs["body"]["start"],
                        "end": kwargs["body"]["end"],
                        "htmlLink": "https://calendar.google.com/event?eid=123",
                    }
                )

            def patch(self, **kwargs):
                parent.patched_calls.append((kwargs["eventId"], kwargs["body"]))
                return _Exec(
                    {
                        "id": kwargs["eventId"],
                        "summary": kwargs["body"].get("summary", "Updated"),
                        "start": kwargs["body"].get("start", {}),
                        "end": kwargs["body"].get("end", {}),
                    }
                )

            def delete(self, **kwargs):
                parent.deleted_ids.append(kwargs["eventId"])
                return _Exec({})

        return _Events()


class FakeTasksService:
    def __init__(self) -> None:
        self.inserted: list[dict] = []
        self.completed: list[str] = []

    def tasks(self):
        parent = self

        class _Tasks:
            def list(self, **kwargs):
                return _Exec(
                    {
                        "items": [
                            {
                                "id": "task_1",
                                "title": "Buy coffee beans",
                                "status": "needsAction",
                                "due": "2026-11-29T00:00:00.000Z",
                            }
                        ]
                    }
                )

            def insert(self, **kwargs):
                parent.inserted.append(kwargs["body"])
                return _Exec({"id": "task_2", **kwargs["body"]})

            def patch(self, **kwargs):
                parent.completed.append(kwargs["task"])
                return _Exec(
                    {"id": kwargs["task"], "title": "Buy coffee beans", "status": "completed"}
                )

        return _Tasks()


class FakeGmailService:
    def __init__(self) -> None:
        self.drafts_created: list[dict] = []
        self.send_called = False

    def users(self):
        parent = self

        class _Messages:
            def list(self, **kwargs):
                return _Exec(
                    {
                        "messages": [{"id": "m_1"}, {"id": "m_2"}],
                        "resultSizeEstimate": 2,
                    }
                )

            def get(self, **kwargs):
                msg_id = kwargs["id"]
                if kwargs.get("format") == "metadata":
                    return _Exec(
                        {
                            "id": msg_id,
                            "snippet": "Hello, confirming the schedule...",
                            "payload": {
                                "headers": [
                                    {"name": "From", "value": "Alex <alex@example.com>"},
                                    {"name": "Subject", "value": "Lab Review"},
                                    {"name": "Date", "value": "Sun, 29 Nov 2026 09:00:00 +0200"},
                                ]
                            },
                        }
                    )
                if msg_id == "m_1":
                    long_text = "A" * 4500
                    encoded = base64.urlsafe_b64encode(long_text.encode("utf-8")).decode("ascii")
                    return _Exec(
                        {
                            "id": "m_1",
                            "payload": {
                                "headers": [
                                    {"name": "From", "value": "Alex <alex@example.com>"},
                                    {"name": "Subject", "value": "Lab Review"},
                                ],
                                "mimeType": "text/plain",
                                "body": {"data": encoded},
                            },
                        }
                    )
                html = (
                    "<html><body><p>Clean <b>HTML</b> message</p>"
                    "<script>x()</script></body></html>"
                )
                encoded_html = base64.urlsafe_b64encode(html.encode("utf-8")).decode("ascii")
                return _Exec(
                    {
                        "id": "m_2",
                        "payload": {
                            "headers": [{"name": "Subject", "value": "HTML Test"}],
                            "mimeType": "multipart/alternative",
                            "parts": [{"mimeType": "text/html", "body": {"data": encoded_html}}],
                        },
                    }
                )

            def send(self, **kwargs):
                parent.send_called = True
                raise AssertionError("send() must never be called")

        class _Drafts:
            def create(self, **kwargs):
                parent.drafts_created.append(kwargs["body"])
                return _Exec({"id": "draft_99"})

        class _Users:
            def messages(self):
                return _Messages()

            def drafts(self):
                return _Drafts()

        return _Users()


def _write_dummy_token(path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '{"token": "fake-access", "refresh_token": "fake-refresh", '
        '"token_uri": "https://oauth2.googleapis.com/token", '
        '"client_id": "cid", "client_secret": "csec", '
        '"expiry": "2099-01-01T00:00:00Z"}',
        encoding="utf-8",
    )


async def test_graceful_degradation_when_token_missing_or_revoked(
    sample_settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = ToolRegistry()
    register_google_workspace_tools(registry, settings=sample_settings)
    list_events = registry.get("list_calendar_events")
    assert list_events is not None

    db = Database(sample_settings.db_path)
    await db.connect()
    try:
        async with httpx.AsyncClient() as http_client:
            ctx = ToolContext(
                chat_id=10,
                db=db,
                settings=sample_settings,
                http_client=http_client,
                media=TurnMediaContext(),
            )
            missing = await list_events.handler(
                {"start_iso": "2026-11-30", "end_iso": "2026-11-30"}, ctx
            )
            assert missing["ok"] is False
            assert missing["auth_required"] is True

            _write_dummy_token(sample_settings.google_token_path)
            expired_creds = SimpleNamespace(valid=False, expired=True, refresh_token="r1")

            def _broken_refresh(req):
                raise RefreshError("invalid_grant")

            expired_creds.refresh = _broken_refresh
            monkeypatch.setattr(
                "tools.google_workspace.Credentials.from_authorized_user_file",
                lambda *a, **kw: expired_creds,
            )
            revoked = await list_events.handler(
                {"start_iso": "2026-11-30", "end_iso": "2026-11-30"}, ctx
            )
            assert revoked["ok"] is False
            assert revoked["auth_required"] is True
    finally:
        await db.close()


async def test_calendar_tasks_and_gmail_tools_with_mocks(
    sample_settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_dummy_token(sample_settings.google_token_path)
    valid_creds = SimpleNamespace(valid=True, expired=False, refresh_token="r1")
    monkeypatch.setattr(
        "tools.google_workspace.Credentials.from_authorized_user_file",
        lambda *a, **kw: valid_creds,
    )

    cal_svc = FakeCalendarService()
    tasks_svc = FakeTasksService()
    gmail_svc = FakeGmailService()
    services = {"calendar": cal_svc, "tasks": tasks_svc, "gmail": gmail_svc}

    registry = ToolRegistry()
    register_google_workspace_tools(
        registry,
        service_factory=lambda name, ver, creds: services[name],
        settings=sample_settings,
    )

    db = Database(sample_settings.db_path)
    await db.connect()
    try:
        async with httpx.AsyncClient() as http_client:
            ctx = ToolContext(
                chat_id=10,
                db=db,
                settings=sample_settings,
                http_client=http_client,
                media=TurnMediaContext(),
            )

            listed_ev = await registry.get("list_calendar_events").handler(
                {"start_iso": "2026-11-30", "end_iso": "2026-11-30"}, ctx
            )
            assert listed_ev["ok"] is True
            assert listed_ev["events"][0]["summary"] == "Systems Engineering Lecture"

            created_ev = await registry.get("create_calendar_event").handler(
                {
                    "summary": "Team Sync",
                    "start_iso": "2026-11-30T14:00:00",
                    "end_iso": "2026-11-30T15:00:00",
                    "location": "Online",
                },
                ctx,
            )
            assert created_ev["ok"] is True
            assert cal_svc.created_bodies[0]["start"]["timeZone"] == "Europe/Bucharest"

            updated_ev = await registry.get("update_calendar_event").handler(
                {"event_id": "ev_new", "summary": "Final Sync"}, ctx
            )
            assert updated_ev["ok"] is True
            assert cal_svc.patched_calls[0][0] == "ev_new"

            listed_tasks = await registry.get("list_google_tasks").handler({}, ctx)
            assert listed_tasks["tasks"][0]["title"] == "Buy coffee beans"

            added_task = await registry.get("add_google_task").handler(
                {"title": "Pay rent", "due_iso": "2026-12-01"}, ctx
            )
            assert added_task["ok"] is True
            assert tasks_svc.inserted[0]["due"].endswith("Z")

            done_task = await registry.get("complete_google_task").handler(
                {"task_id": "task_1"}, ctx
            )
            assert done_task["status"] == "completed"
            assert tasks_svc.completed == ["task_1"]

            found_mail = await registry.get("search_gmail").handler(
                {"query": "is:unread"}, ctx
            )
            assert len(found_mail["messages"]) == 2

            read_plain = await registry.get("read_gmail_message").handler(
                {"message_id": "m_1"}, ctx
            )
            assert read_plain["truncated"] is True
            assert len(read_plain["body"]) == 3800

            read_html = await registry.get("read_gmail_message").handler(
                {"message_id": "m_2"}, ctx
            )
            assert "Clean HTML message" in read_html["body"]
            assert "x()" not in read_html["body"]

            # Verify CR/LF sanitization against MIME header injection
            draft = await registry.get("create_gmail_draft").handler(
                {
                    "to": "colleague@example.com\r\nBcc: evil@attacker.test",
                    "subject": "Project Question\nX-Injected: bad",
                    "body": "Hello, thank you!",
                },
                ctx,
            )
            assert draft["ok"] is True
            assert draft["draft_id"] == "draft_99"
            assert gmail_svc.send_called is False
            raw_b64 = gmail_svc.drafts_created[0]["message"]["raw"]
            parsed_msg = message_from_bytes(
                base64.urlsafe_b64decode(raw_b64), policy=default_email_policy
            )
            assert "\r" not in str(parsed_msg["To"])
            assert "\n" not in str(parsed_msg["To"])
            assert parsed_msg["Bcc"] is None
            assert parsed_msg["X-Injected"] is None
            assert "Project Question" in str(parsed_msg["Subject"])
    finally:
        await db.close()


async def test_delete_calendar_event_requires_tier2_confirmation(
    sample_settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_dummy_token(sample_settings.google_token_path)
    valid_creds = SimpleNamespace(valid=True, expired=False, refresh_token="r1")
    monkeypatch.setattr(
        "tools.google_workspace.Credentials.from_authorized_user_file",
        lambda *a, **kw: valid_creds,
    )
    cal_svc = FakeCalendarService()
    registry = ToolRegistry()
    register_google_workspace_tools(
        registry,
        service_factory=lambda name, ver, creds: cal_svc,
        settings=sample_settings,
    )

    step_call = SimpleNamespace(
        type="function_call",
        id="call_cal_del",
        name="delete_calendar_event",
        arguments={"event_id": "ev_1", "event_summary": "Systems Engineering Lecture"},
    )
    responses = [
        SimpleNamespace(id="i1", steps=[step_call], output_text=None),
        SimpleNamespace(id="i2", steps=[], output_text="Please confirm deletion via buttons."),
    ]

    class _FakeInteractions:
        async def create(self, **kwargs):
            return responses.pop(0)

    fake_client = SimpleNamespace(aio=SimpleNamespace(interactions=_FakeInteractions()))
    db = Database(sample_settings.db_path)
    await db.connect()
    confirmations = ConfirmationManager(db, sample_settings)
    runner = AgentRunner(
        settings=sample_settings,
        db=db,
        registry=registry,
        confirmations=confirmations,
        genai_client=fake_client,  # type: ignore[arg-type]
    )

    try:
        async with httpx.AsyncClient() as http_client:
            ctx = ToolContext(
                chat_id=10,
                db=db,
                settings=sample_settings,
                http_client=http_client,
                media=TurnMediaContext(),
            )
            reply = await runner.run_turn(
                10, "Delete lecture from calendar", TurnMediaContext(), ctx
            )
            assert cal_svc.deleted_ids == []
            assert len(reply.pending_confirmations) == 1
            _, kb = reply.pending_confirmations[0]
            action, _, token = kb.inline_keyboard[0][0].callback_data.partition(":")
            ok, msg = await confirmations.process_callback(action, token, 10, registry, ctx)
            assert ok is True
            assert cal_svc.deleted_ids == ["ev_1"]
            assert "Executed" in msg
    finally:
        await db.close()


async def test_morning_digest_includes_workspace_sections_when_configured(
    sample_settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = Database(sample_settings.db_path)
    await db.connect()
    sent_messages: list[str] = []

    class _FakeBot:
        async def send_message(self, chat_id, text, parse_mode=None):
            sent_messages.append(text)

    async def _fake_github_get_file(*args, **kwargs):
        return "- [ ] Test Obsidian\n", "sha"

    async def _fake_digest_summary(settings, now_local):
        return {
            "available": True,
            "events": [{"start": "2026-11-30T10:00:00+02:00", "summary": "OS Lecture"}],
            "tasks": [{"title": "Buy coffee beans", "due": "2026-11-30"}],
            "unread_emails": [{"from": "Alex <alex@example.com>", "subject": "Homework 2"}],
            "unread_count": 3,
        }

    monkeypatch.setattr("tools.reminders.github_get_file", _fake_github_get_file)
    monkeypatch.setattr("tools.reminders.fetch_workspace_digest_summary", _fake_digest_summary)
    monkeypatch.setattr("tools.reminders.read_vm_metrics", lambda: {"ram_used_percent": 30.0})

    ctx = SimpleNamespace(
        bot=_FakeBot(),
        application=SimpleNamespace(
            bot_data={
                "db": db,
                "settings": sample_settings,
                "http_client": httpx.AsyncClient(),
            }
        ),
    )

    try:
        await send_morning_digest(ctx)  # type: ignore[arg-type]
        assert len(sent_messages) == 1
        body = sent_messages[0]
        assert "Google Calendar today" in body
        assert "OS Lecture" in body
        assert "Active / Due Google Tasks" in body
        assert "Buy coffee beans" in body
        assert "Important unread Gmail (3)" in body
        assert "Homework 2" in body
        assert datetime.now(sample_settings.tz).strftime("%d.%m.%Y") in body
    finally:
        await ctx.application.bot_data["http_client"].aclose()
        await db.close()

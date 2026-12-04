"""Phase 3 tests: Drive, Sheets, Contacts, long-term memory, token optimization & UX helpers."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from telegram.error import BadRequest

from config import MAX_DRIVE_BINARY_BYTES, MAX_TOOL_TEXT_CHARS
from core.agent import AgentRunner
from core.confirmations import ConfirmationManager
from core.db import Database
from core.media import TurnMediaContext
from core.prompts import (
    STATIC_SYSTEM_INSTRUCTION,
    build_dynamic_turn_context,
    build_system_instruction,
)
from core.registry import ToolContext, ToolRegistry
from core.telegram_utils import send_safe_message, split_telegram_message
from tools.google.drive_sheets_contacts import register_drive_sheets_contacts_tools
from tools.memory import register_memory_tools
from tools.reminders import build_morning_digest_text, register_reminder_tools


def _make_ctx(sample_settings: Any, db: Database, chat_id: int = 12345) -> ToolContext:
    return ToolContext(
        chat_id=chat_id,
        db=db,
        settings=sample_settings,
        http_client=MagicMock(spec=httpx.AsyncClient),
        media=TurnMediaContext(),
        job_queue=None,
    )


async def _call_tool(
    registry: ToolRegistry, name: str, args: dict[str, Any], ctx: ToolContext
) -> dict[str, Any]:
    spec = registry.get(name)
    assert spec is not None
    return await spec.handler(args, ctx)


def _enable_mock_google_auth(sample_settings: Any, monkeypatch: Any) -> None:
    sample_settings.google_token_path.parent.mkdir(parents=True, exist_ok=True)
    sample_settings.google_token_path.write_text("{}", encoding="utf-8")
    valid_creds = SimpleNamespace(valid=True, expired=False, refresh_token="r1")
    monkeypatch.setattr(
        "tools.google.auth.Credentials.from_authorized_user_file",
        lambda *_a, **_kw: valid_creds,
    )


def _mock_exec(return_value: Any) -> MagicMock:
    req = MagicMock()
    req.http = None
    req.execute.return_value = return_value
    return req


class _FakeInteractions:
    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return self._responses.pop(0)


@pytest.mark.asyncio
async def test_search_contacts_primary_and_fallback(
    sample_settings: Any, tmp_path: Any, monkeypatch: Any
) -> None:
    _enable_mock_google_auth(sample_settings, monkeypatch)
    db = Database(tmp_path / "c.db")
    await db.connect()

    people_primary = MagicMock()
    people_primary.people.return_value.searchContacts.return_value.execute.return_value = {
        "results": [
            {
                "person": {
                    "names": [{"displayName": "Alex Taylor"}],
                    "emailAddresses": [{"value": "alex@example.com"}],
                    "phoneNumbers": [{"value": "+15550100100"}],
                }
            }
        ]
    }
    registry = ToolRegistry()
    register_drive_sheets_contacts_tools(
        registry, service_factory=lambda _c, _s, _v: people_primary
    )
    res = await _call_tool(
        registry, "search_contacts", {"query": "Alex"}, _make_ctx(sample_settings, db)
    )
    assert res["ok"] is True
    assert res["contacts"] == [
        {"name": "Alex Taylor", "emails": ["alex@example.com"], "phones": ["+15550100100"]}
    ]

    people_fallback = MagicMock()
    people_fallback.people.return_value.searchContacts.return_value.execute.return_value = {
        "results": []
    }
    conns = people_fallback.people.return_value.connections.return_value
    conns.list.return_value.execute.return_value = {
        "connections": [
            {
                "names": [{"displayName": "Jordan Smith"}],
                "emailAddresses": [{"value": "jordan@example.com"}],
                "phoneNumbers": [],
            },
            {
                "names": [{"displayName": "Other Contact"}],
                "emailAddresses": [{"value": "other@example.com"}],
                "phoneNumbers": [],
            },
        ]
    }
    reg2 = ToolRegistry()
    register_drive_sheets_contacts_tools(reg2, service_factory=lambda _c, _s, _v: people_fallback)
    res2 = await _call_tool(
        reg2, "search_contacts", {"query": "jordan"}, _make_ctx(sample_settings, db)
    )
    assert res2["ok"] is True
    assert len(res2["contacts"]) == 1
    assert res2["contacts"][0]["emails"] == ["jordan@example.com"]
    await db.close()


@pytest.mark.asyncio
async def test_drive_search_and_read_variants(
    sample_settings: Any, tmp_path: Any, monkeypatch: Any
) -> None:
    _enable_mock_google_auth(sample_settings, monkeypatch)
    db = Database(tmp_path / "d.db")
    await db.connect()
    ctx = _make_ctx(sample_settings, db)

    drive_svc = MagicMock()
    drive_svc.files.return_value.list.return_value.execute.return_value = {
        "files": [
            {
                "id": "doc1",
                "name": "Project.docx",
                "mimeType": "application/vnd.google-apps.document",
                "modifiedTime": "2026-11-30T08:00:00Z",
                "webViewLink": "https://drive.google.com/doc1",
            }
        ]
    }

    registry = ToolRegistry()
    register_drive_sheets_contacts_tools(registry, service_factory=lambda _c, _s, _v: drive_svc)

    search_res = await _call_tool(registry, "search_drive_files", {"query": "Project"}, ctx)
    assert search_res["ok"] is True
    assert search_res["files"][0]["id"] == "doc1"

    long_text = "A" * (MAX_TOOL_TEXT_CHARS + 250)
    drive_svc.files.return_value.get.return_value = _mock_exec(
        {
            "id": "doc1",
            "name": "Project",
            "mimeType": "application/vnd.google-apps.document",
            "size": "0",
        }
    )
    drive_svc.files.return_value.export_media.return_value = _mock_exec(long_text.encode("utf-8"))
    doc_res = await _call_tool(registry, "read_drive_file", {"file_id": "doc1"}, ctx)
    assert doc_res["ok"] is True
    assert doc_res["truncated"] is True
    assert len(doc_res["content"]) == MAX_TOOL_TEXT_CHARS
    drive_svc.files.return_value.export_media.assert_called_with(
        fileId="doc1", mimeType="text/plain"
    )

    drive_svc.files.return_value.get.return_value = _mock_exec(
        {
            "id": "sh1",
            "name": "Budget",
            "mimeType": "application/vnd.google-apps.spreadsheet",
            "size": "0",
        }
    )
    drive_svc.files.return_value.export_media.return_value = _mock_exec(b"col1,col2\n1,2\n")
    sheet_res = await _call_tool(registry, "read_drive_file", {"file_id": "sh1"}, ctx)
    assert sheet_res["ok"] is True
    assert "col1,col2" in sheet_res["content"]
    drive_svc.files.return_value.export_media.assert_called_with(
        fileId="sh1", mimeType="text/csv"
    )

    fake_page = MagicMock()
    fake_page.extract_text.return_value = "Embedded Systems Lecture - Chapter 1"
    fake_reader = MagicMock()
    fake_reader.pages = [fake_page]
    monkeypatch.setattr("tools.google.drive_sheets_contacts.PdfReader", lambda _bio: fake_reader)
    drive_svc.files.return_value.get.return_value = _mock_exec(
        {"id": "pdf1", "name": "Lecture.pdf", "mimeType": "application/pdf", "size": "1024"}
    )
    drive_svc.files.return_value.get_media.return_value = _mock_exec(b"%PDF-1.4 fake")
    pdf_res = await _call_tool(registry, "read_drive_file", {"file_id": "pdf1"}, ctx)
    assert pdf_res["ok"] is True
    assert "Embedded Systems" in pdf_res["content"]

    drive_svc.files.return_value.get.return_value = _mock_exec(
        {
            "id": "bigpdf",
            "name": "Big.pdf",
            "mimeType": "application/pdf",
            "size": str(MAX_DRIVE_BINARY_BYTES + 1),
        }
    )
    big_res = await _call_tool(registry, "read_drive_file", {"file_id": "bigpdf"}, ctx)
    assert big_res["ok"] is False
    assert "5 MB" in big_res["error"]

    await db.close()


@pytest.mark.asyncio
async def test_sheets_read_and_append(
    sample_settings: Any, tmp_path: Any, monkeypatch: Any
) -> None:
    _enable_mock_google_auth(sample_settings, monkeypatch)
    db = Database(tmp_path / "s.db")
    await db.connect()
    ctx = _make_ctx(sample_settings, db)

    sheets_svc = MagicMock()
    values_api = sheets_svc.spreadsheets.return_value.values.return_value
    values_api.get.return_value.execute.return_value = {
        "range": "Sheet1!A1:B2",
        "values": [["Date", "Amount"], ["2026-11-30", "45"]],
    }
    values_api.append.return_value.execute.return_value = {
        "updates": {"updatedRange": "Sheet1!A3:B3", "updatedRows": 1}
    }

    registry = ToolRegistry()
    register_drive_sheets_contacts_tools(registry, service_factory=lambda _c, _s, _v: sheets_svc)

    read_res = await _call_tool(
        registry,
        "read_sheet_range",
        {"spreadsheet_id": "abc", "range_name": "Sheet1!A1:B2"},
        ctx,
    )
    assert read_res["ok"] is True
    assert read_res["values"][1] == ["2026-11-30", "45"]

    append_res = await _call_tool(
        registry,
        "append_sheet_row",
        {"spreadsheet_id": "abc", "range_name": "Sheet1!A:B", "values": ["2026-12-01", 50]},
        ctx,
    )
    assert append_res["ok"] is True
    assert append_res["updated_rows"] == 1
    sheets_svc.spreadsheets.return_value.values.return_value.append.assert_called_once_with(
        spreadsheetId="abc",
        range="Sheet1!A:B",
        valueInputOption="USER_ENTERED",
        insertDataOption="INSERT_ROWS",
        body={"values": [["2026-12-01", 50]]},
    )
    await db.close()


@pytest.mark.asyncio
async def test_long_term_memory_and_reset_preserves_facts_and_prefs(
    sample_settings: Any, tmp_path: Any
) -> None:
    db = Database(tmp_path / "mem.db")
    await db.connect()
    ctx = _make_ctx(sample_settings, db)

    registry = ToolRegistry()
    register_memory_tools(registry)

    rem_res = await _call_tool(
        registry,
        "remember_fact",
        {"key": "expenses_sheet_id", "value": "sheet-xyz-123"},
        ctx,
    )
    assert rem_res["ok"] is True

    await db.set_preferred_model(12345, "gemini-4-neon")
    await db.create_reminder(12345, "Test", "2026-12-01T09:00:00+02:00")
    await db.add_message(12345, "user", "Hello")
    await db.update_session(12345, "inter-1", 1)

    facts = await db.list_facts()
    turn_ctx = build_dynamic_turn_context(sample_settings, facts)
    assert "<user_long_term_memory>" in turn_ctx
    assert "expenses_sheet_id: sheet-xyz-123" in turn_ctx
    ro_settings = replace(
        sample_settings,
        bot_language="ro",
        assistant_owner_name="Alex",
        blocked_services=frozenset({"protected-worker"}),
    )
    ro_instruction = build_system_instruction(ro_settings)
    assert "Romanian" in ro_instruction
    assert "Alex" in ro_instruction
    assert "protected-worker" in ro_instruction
    assert "2026-" not in STATIC_SYSTEM_INSTRUCTION

    await db.reset_session(12345, clear_history=True)
    assert await db.get_recent_messages(12345, limit=10) == []
    assert len(await db.list_facts()) == 1
    assert await db.get_preferred_model(12345) == "gemini-4-neon"
    assert len(await db.list_reminders(12345, status="pending")) == 1

    del_res = await _call_tool(registry, "forget_fact", {"key": "expenses_sheet_id"}, ctx)
    assert del_res == {"ok": True, "key": "expenses_sheet_id", "deleted": True}
    assert await db.list_facts() == []
    await db.close()


@pytest.mark.asyncio
async def test_cancel_reminder_enforces_chat_id_scope(
    sample_settings: Any, tmp_path: Any
) -> None:
    db = Database(tmp_path / "rem_scope.db")
    await db.connect()
    registry = ToolRegistry()
    register_reminder_tools(registry)

    rem = await db.create_reminder(111, "Owner reminder", "2026-12-30T10:00:00+02:00")
    wrong_ctx = _make_ctx(sample_settings, db, chat_id=222)
    res_wrong = await _call_tool(registry, "cancel_reminder", {"reminder_id": rem.id}, wrong_ctx)
    assert res_wrong["ok"] is False

    right_ctx = _make_ctx(sample_settings, db, chat_id=111)
    res_right = await _call_tool(registry, "cancel_reminder", {"reminder_id": rem.id}, right_ctx)
    assert res_right["ok"] is True
    await db.close()


@pytest.mark.asyncio
async def test_usage_logging_and_once_per_day_threshold_warning(
    sample_settings: Any, tmp_path: Any
) -> None:
    settings = replace(sample_settings, daily_token_warning_threshold=1000)
    db = Database(tmp_path / "usage.db")
    await db.connect()
    ctx = _make_ctx(settings, db)

    registry = ToolRegistry()
    usage = SimpleNamespace(
        total_input_tokens=700,
        total_output_tokens=150,
        total_cached_tokens=300,
        total_tokens=1150,
    )
    inter1 = SimpleNamespace(id="inter-u1", steps=[], output_text="Result OK", usage=usage)
    inter2 = SimpleNamespace(id="inter-u2", steps=[], output_text="Result 2", usage=usage)

    fake_resource = _FakeInteractions([inter1, inter2])
    fake_client = SimpleNamespace(aio=SimpleNamespace(interactions=fake_resource))

    runner = AgentRunner(
        settings=settings,
        db=db,
        registry=registry,
        confirmations=ConfirmationManager(db, settings),
        genai_client=fake_client,  # type: ignore[arg-type]
    )

    reply1 = await runner.run_turn(12345, "Test 1", TurnMediaContext(), ctx)
    assert reply1.text == "Result OK"
    assert reply1.usage_warning is not None
    assert "1,150" in reply1.usage_warning
    assert fake_resource.calls[0]["system_instruction"] == build_system_instruction(settings)

    reply2 = await runner.run_turn(12345, "Test 2", TurnMediaContext(), ctx)
    assert reply2.usage_warning is None

    day_start = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    summary = await db.get_usage_summary(day_start)
    assert len(summary) == 1
    assert summary[0]["calls"] == 2
    assert summary[0]["total_tokens"] == 2300
    assert summary[0]["cached_tokens"] == 600
    await db.close()


@pytest.mark.asyncio
async def test_zero_token_morning_digest(
    sample_settings: Any, tmp_path: Any, monkeypatch: Any
) -> None:
    db = Database(tmp_path / "digest.db")
    await db.connect()

    await db.create_reminder(
        sample_settings.allowed_user_id,
        "Submit assignment",
        "2026-11-30T14:00:00+02:00",
    )

    async def fake_github_get_file(
        _http: Any, _settings: Any, _path: str
    ) -> tuple[str | None, None]:
        return "- [ ] Buy train ticket\n- [x] Done task\n", None

    async def fake_fetch_workspace(_settings: Any, _now: Any) -> dict[str, Any]:
        return {
            "available": True,
            "events": [{"summary": "AI Lecture", "start": "2026-11-30T10:00:00+02:00"}],
            "tasks": [{"title": "Review PR"}],
            "unread_emails": [],
            "unread_count": 0,
        }

    monkeypatch.setattr("tools.reminders.github_get_file", fake_github_get_file)
    monkeypatch.setattr("tools.reminders.fetch_workspace_digest_summary", fake_fetch_workspace)

    now_local = datetime(2026, 11, 30, 8, 0, tzinfo=sample_settings.tz)
    text = await build_morning_digest_text(
        db, sample_settings, MagicMock(spec=httpx.AsyncClient), now_local=now_local
    )
    assert "Daily Digest for 30.11.2026" in text
    assert "AI Lecture" in text
    assert "Review PR" in text
    assert "Submit assignment" in text
    assert "Buy train ticket" in text

    ro_settings = replace(sample_settings, bot_language="ro")
    ro_text = await build_morning_digest_text(
        db, ro_settings, MagicMock(spec=httpx.AsyncClient), now_local=now_local
    )
    assert "Digest pentru 30.11.2026" in ro_text
    await db.close()


@pytest.mark.asyncio
async def test_telegram_chunking_and_markdown_fallback() -> None:
    part_a = ("Paragraph one with long text. " * 120).strip()
    part_b = ("Paragraph two with long text. " * 120).strip()
    combined = f"{part_a}\n\n{part_b}"
    chunks = split_telegram_message(combined, limit=4000)
    assert len(chunks) >= 2
    assert all(len(c) <= 4000 for c in chunks)

    calls: list[dict[str, Any]] = []

    class FakeMessage:
        async def reply_text(self, text: str, **kwargs: Any) -> None:
            calls.append({"text": text, **kwargs})
            if kwargs.get("parse_mode") == "Markdown":
                raise BadRequest("Can't parse entities")

    await send_safe_message(FakeMessage(), "Text *invalid_markdown")
    assert len(calls) == 2
    assert calls[0]["parse_mode"] == "Markdown"
    assert "parse_mode" not in calls[1]

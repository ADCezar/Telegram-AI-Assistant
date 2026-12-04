"""Unit tests for Obsidian vault tools using mocked GitHub REST API responses."""

from __future__ import annotations

import base64
import json

import httpx

from config import MAX_WEBPAGE_BYTES
from core.db import Database
from core.media import TurnMediaContext
from core.registry import ToolContext, ToolRegistry
from tools.obsidian import register_obsidian_tools


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


async def test_save_note_with_staged_attachment_and_existing_custom_path(sample_settings) -> None:
    recorded: list[tuple[str, str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else {}
        recorded.append((request.method, str(request.url), body))
        if request.method == "GET" and "/contents/02_Notes/existing.md" in str(request.url):
            return httpx.Response(200, json={"content": _b64("# Old"), "sha": "existing_sha"})
        return httpx.Response(
            201,
            json={"content": {"html_url": "https://github.com/owner/vault/blob/main/file"}},
        )

    transport = httpx.MockTransport(handler)
    registry = ToolRegistry()
    register_obsidian_tools(registry, settings=sample_settings)
    spec = registry.get("save_obsidian_note")
    assert spec is not None

    media = TurnMediaContext()
    att = media.add("document", "slides.pdf", "application/pdf", b"%PDF-1.4 fake")

    db = Database(sample_settings.db_path)
    await db.connect()
    try:
        async with httpx.AsyncClient(transport=transport) as client:
            ctx = ToolContext(
                chat_id=10,
                db=db,
                settings=sample_settings,
                http_client=client,
                media=media,
            )
            result = await spec.handler(
                {
                    "title": "Lecture Notes",
                    "markdown_body": "- Key point 1",
                    "folder": "02_Notes",
                    "slug": "lecture-notes",
                    "tags": ["study", "systems"],
                    "attachment_ref": att.ref_id,
                },
                ctx,
            )
            existing = await spec.handler(
                {
                    "title": "Duplicate",
                    "markdown_body": "Body",
                    "path": "02_Notes/existing.md",
                },
                ctx,
            )
    finally:
        await db.close()

    assert result["ok"] is True
    assert result["path"].startswith("02_Notes/")
    assert result["attachment_path"].startswith("00_Inbox/attachments/")
    assert len(recorded) == 3  # 2 PUTs + 1 GET check for existing.md
    assert "00_Inbox/attachments/" in recorded[0][1]
    decoded_md = base64.b64decode(recorded[1][2]["content"]).decode("utf-8")
    assert "![[" in decoded_md
    assert "- Key point 1" in decoded_md

    assert existing["ok"] is False
    assert "append_to_obsidian_note" in existing["error"]


async def test_manage_quick_tasks_list_add_complete(sample_settings) -> None:
    file_state = {
        "content": "---\ntitle: Quick Tasks\n---\n\n# Quick Tasks\n\n- [ ] Buy USB-C cable\n",
        "sha": "sha1",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(
                200,
                json={"content": _b64(file_state["content"]), "sha": file_state["sha"]},
            )
        if request.method == "PUT":
            payload = json.loads(request.content.decode("utf-8"))
            file_state["content"] = base64.b64decode(payload["content"]).decode("utf-8")
            file_state["sha"] = "sha2"
            return httpx.Response(
                200,
                json={"content": {"html_url": "https://github.com/owner/vault/Quick_Tasks.md"}},
            )
        return httpx.Response(404)

    registry = ToolRegistry()
    register_obsidian_tools(registry, settings=sample_settings)
    spec = registry.get("manage_quick_tasks")
    assert spec is not None

    db = Database(sample_settings.db_path)
    await db.connect()
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            ctx = ToolContext(
                chat_id=10,
                db=db,
                settings=sample_settings,
                http_client=client,
                media=TurnMediaContext(),
            )
            listed = await spec.handler({"action": "list"}, ctx)
            assert listed["open_tasks"] == ["Buy USB-C cable"]

            added = await spec.handler({"action": "add", "task_text": "Review PR"}, ctx)
            assert added["ok"] is True
            assert "- [ ] Review PR" in file_state["content"]

            completed = await spec.handler({"action": "complete", "task_text": "USB-C"}, ctx)
            assert completed["ok"] is True
            assert "- [x] Buy USB-C cable" in file_state["content"]
    finally:
        await db.close()


async def test_search_respects_folder_prefix_on_code_search_and_reads_note(sample_settings) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/git/trees/" in url:
            return httpx.Response(
                200,
                json={
                    "tree": [
                        {"type": "blob", "path": "01_Projects/Bot/01_SPEC.md"},
                        {"type": "blob", "path": "02_Notes/Other.md"},
                        {"type": "blob", "path": ".obsidian/workspace.json"},
                    ]
                },
            )
        if "/search/code" in url:
            return httpx.Response(
                200,
                json={
                    "items": [
                        {"path": "02_Notes/Other.md"},
                        {"path": "01_Projects/Bot/02_ARCH.md"},
                    ]
                },
            )
        if "/contents/01_Projects/Bot/01_SPEC.md" in url:
            return httpx.Response(
                200,
                json={"content": _b64("# Spec\nHello"), "sha": "abc"},
            )
        return httpx.Response(404)

    registry = ToolRegistry()
    register_obsidian_tools(registry, settings=sample_settings)
    search_spec = registry.get("search_obsidian_vault")
    read_spec = registry.get("read_obsidian_note")
    assert search_spec is not None and read_spec is not None

    db = Database(sample_settings.db_path)
    await db.connect()
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            ctx = ToolContext(
                chat_id=10,
                db=db,
                settings=sample_settings,
                http_client=client,
                media=TurnMediaContext(),
            )
            found = await search_spec.handler(
                {"query": "SPEC", "folder_prefix": "01_Projects"}, ctx
            )
            assert found["matches"] == [
                "01_Projects/Bot/01_SPEC.md",
                "01_Projects/Bot/02_ARCH.md",
            ]

            note = await read_spec.handler({"path": "01_Projects/Bot/01_SPEC.md"}, ctx)
            assert note["ok"] is True
            assert "Hello" in note["content"]
    finally:
        await db.close()


async def test_fetch_webpage_streaming_cap_and_redirect_limit(sample_settings) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "loop" in str(request.url):
            return httpx.Response(302, headers={"Location": "https://8.8.8.8/loop"})
        huge_body = (
            "<html><title>Big</title><body>"
            + ("X" * (MAX_WEBPAGE_BYTES + 5000))
            + "</body></html>"
        )
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html; charset=utf-8"},
            content=huge_body.encode("utf-8"),
        )

    registry = ToolRegistry()
    register_obsidian_tools(registry, settings=sample_settings)
    fetch_spec = registry.get("fetch_webpage_preview")
    assert fetch_spec is not None

    db = Database(sample_settings.db_path)
    await db.connect()
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            ctx = ToolContext(
                chat_id=10,
                db=db,
                settings=sample_settings,
                http_client=client,
                media=TurnMediaContext(),
            )
            ok_res = await fetch_spec.handler({"url": "https://8.8.8.8/page"}, ctx)
            assert ok_res["ok"] is True
            assert ok_res["title"] == "Big"
            assert len(ok_res["text"]) <= 3800

            loop_res = await fetch_spec.handler({"url": "https://8.8.8.8/loop"}, ctx)
            assert loop_res["ok"] is False
            assert "redirect" in loop_res["error"].lower()
    finally:
        await db.close()

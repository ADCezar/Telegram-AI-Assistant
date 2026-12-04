"""Google Tasks v1 tools."""

from __future__ import annotations

import re
from datetime import datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo

from core.registry import RiskTier, ToolContext, ToolRegistry, ToolSpec
from tools.google.auth import GoogleAuthError, ServiceFactory, auth_error_result, run_google_call


def normalize_task_due(raw: str, tz: ZoneInfo) -> str:
    cleaned = raw.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", cleaned):
        day = datetime.fromisoformat(cleaned).date()
        return datetime.combine(day, time(0, 0, 0), tzinfo=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
    dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def register_tasks_tools(
    registry: ToolRegistry,
    service_factory: ServiceFactory | None = None,
) -> None:
    async def handle_list_google_tasks(
        args: dict[str, Any], ctx: ToolContext
    ) -> dict[str, Any]:
        include_completed = bool(args.get("include_completed", False))
        try:
            items = await run_google_call(
                ctx.settings,
                "tasks",
                "v1",
                lambda svc: (
                    svc.tasks()
                    .list(
                        tasklist="@default",
                        showCompleted=include_completed,
                        showHidden=include_completed,
                        maxResults=30,
                    )
                    .execute()
                    .get("items", [])
                ),
                service_factory=service_factory,
            )
        except GoogleAuthError as exc:
            return auth_error_result(exc)

        return {
            "ok": True,
            "tasks": [
                {
                    "id": t.get("id", ""),
                    "title": t.get("title", ""),
                    "status": t.get("status", "needsAction"),
                    "due": (t.get("due") or "")[:10],
                    "notes": (t.get("notes") or "")[:200],
                }
                for t in items
            ],
        }

    async def handle_add_google_task(
        args: dict[str, Any], ctx: ToolContext
    ) -> dict[str, Any]:
        title = str(args.get("title", "")).strip()
        if not title:
            return {"ok": False, "error": "title is required."}
        body: dict[str, Any] = {"title": title}
        if args.get("notes"):
            body["notes"] = str(args["notes"]).strip()
        if args.get("due_iso"):
            try:
                body["due"] = normalize_task_due(str(args["due_iso"]), ctx.settings.tz)
            except ValueError as exc:
                return {"ok": False, "error": f"Invalid due_iso: {exc}"}

        try:
            created = await run_google_call(
                ctx.settings,
                "tasks",
                "v1",
                lambda svc: svc.tasks().insert(tasklist="@default", body=body).execute(),
                service_factory=service_factory,
            )
        except GoogleAuthError as exc:
            return auth_error_result(exc)

        return {
            "ok": True,
            "task_id": created.get("id", ""),
            "title": created.get("title", title),
            "due": (created.get("due") or "")[:10],
        }

    async def handle_complete_google_task(
        args: dict[str, Any], ctx: ToolContext
    ) -> dict[str, Any]:
        task_id = str(args.get("task_id", "")).strip()
        if not task_id:
            return {"ok": False, "error": "task_id is required."}
        try:
            updated = await run_google_call(
                ctx.settings,
                "tasks",
                "v1",
                lambda svc: (
                    svc.tasks()
                    .patch(tasklist="@default", task=task_id, body={"status": "completed"})
                    .execute()
                ),
                service_factory=service_factory,
            )
        except GoogleAuthError as exc:
            return auth_error_result(exc)
        return {
            "ok": True,
            "task_id": updated.get("id", task_id),
            "title": updated.get("title", ""),
            "status": updated.get("status", "completed"),
        }

    registry.register(
        ToolSpec(
            name="list_google_tasks",
            description="List personal tasks from Google Tasks.",
            parameters={
                "type": "object",
                "properties": {
                    "include_completed": {"type": "boolean", "description": "Include completed."}
                },
            },
            risk_tier=RiskTier.READ,
            handler=handle_list_google_tasks,
        )
    )

    registry.register(
        ToolSpec(
            name="add_google_task",
            description="Add a personal task or deadline to Google Tasks.",
            parameters={
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Task title."},
                    "notes": {"type": "string", "description": "Optional notes."},
                    "due_iso": {"type": "string", "description": "Optional YYYY-MM-DD or ISO."},
                },
                "required": ["title"],
            },
            risk_tier=RiskTier.SAFE_WRITE,
            handler=handle_add_google_task,
        )
    )

    registry.register(
        ToolSpec(
            name="complete_google_task",
            description="Mark a Google Task completed by task_id.",
            parameters={
                "type": "object",
                "properties": {"task_id": {"type": "string", "description": "Task ID."}},
                "required": ["task_id"],
            },
            risk_tier=RiskTier.SAFE_WRITE,
            handler=handle_complete_google_task,
        )
    )

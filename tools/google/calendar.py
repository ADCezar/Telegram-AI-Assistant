"""Google Calendar v3 tools."""

from __future__ import annotations

import re
from datetime import datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from config import Settings
from core.i18n import t
from core.registry import RiskTier, ToolContext, ToolRegistry, ToolSpec
from tools.google.auth import GoogleAuthError, ServiceFactory, auth_error_result, run_google_call


def normalize_iso_datetime(raw: str, tz: ZoneInfo, end_of_day: bool = False) -> str:
    cleaned = raw.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", cleaned):
        day = datetime.fromisoformat(cleaned).date()
        boundary = time(23, 59, 59) if end_of_day else time(0, 0, 0)
        return datetime.combine(day, boundary, tzinfo=tz).isoformat()
    dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(tz).isoformat()


def format_event_summary(ev: dict[str, Any]) -> dict[str, Any]:
    start = ev.get("start", {}).get("dateTime") or ev.get("start", {}).get("date") or ""
    end = ev.get("end", {}).get("dateTime") or ev.get("end", {}).get("date") or ""
    return {
        "id": ev.get("id", ""),
        "summary": ev.get("summary", "(Untitled)"),
        "start": start,
        "end": end,
        "location": ev.get("location", ""),
        "description": (ev.get("description") or "")[:300],
    }


def register_calendar_tools(
    registry: ToolRegistry,
    service_factory: ServiceFactory | None = None,
    settings: Settings | None = None,
) -> None:
    lang = settings.bot_language if settings is not None else "en"

    async def handle_list_calendar_events(
        args: dict[str, Any], ctx: ToolContext
    ) -> dict[str, Any]:
        start_raw = str(args.get("start_iso", "")).strip()
        end_raw = str(args.get("end_iso", "")).strip()
        query = args.get("query")
        if not start_raw or not end_raw:
            return {"ok": False, "error": "start_iso and end_iso are required."}
        try:
            time_min = normalize_iso_datetime(start_raw, ctx.settings.tz, end_of_day=False)
            time_max = normalize_iso_datetime(end_raw, ctx.settings.tz, end_of_day=True)
        except ValueError as exc:
            return {"ok": False, "error": f"Invalid ISO datetime: {exc}"}

        try:
            items = await run_google_call(
                ctx.settings,
                "calendar",
                "v3",
                lambda svc: (
                    svc.events()
                    .list(
                        calendarId="primary",
                        timeMin=time_min,
                        timeMax=time_max,
                        q=str(query).strip() if query else None,
                        singleEvents=True,
                        orderBy="startTime",
                        maxResults=25,
                    )
                    .execute()
                    .get("items", [])
                ),
                service_factory=service_factory,
            )
        except GoogleAuthError as exc:
            return auth_error_result(exc)

        return {"ok": True, "events": [format_event_summary(ev) for ev in items]}

    async def handle_create_calendar_event(
        args: dict[str, Any], ctx: ToolContext
    ) -> dict[str, Any]:
        summary = str(args.get("summary", "")).strip()
        start_raw = str(args.get("start_iso", "")).strip()
        end_raw = str(args.get("end_iso", "")).strip()
        if not summary or not start_raw or not end_raw:
            return {"ok": False, "error": "summary, start_iso, and end_iso are required."}
        try:
            start_iso = normalize_iso_datetime(start_raw, ctx.settings.tz)
            end_iso = normalize_iso_datetime(end_raw, ctx.settings.tz)
        except ValueError as exc:
            return {"ok": False, "error": f"Invalid ISO datetime: {exc}"}

        body: dict[str, Any] = {
            "summary": summary,
            "start": {"dateTime": start_iso, "timeZone": ctx.settings.timezone_name},
            "end": {"dateTime": end_iso, "timeZone": ctx.settings.timezone_name},
        }
        if args.get("description"):
            body["description"] = str(args["description"]).strip()
        if args.get("location"):
            body["location"] = str(args["location"]).strip()

        try:
            created = await run_google_call(
                ctx.settings,
                "calendar",
                "v3",
                lambda svc: svc.events().insert(calendarId="primary", body=body).execute(),
                service_factory=service_factory,
            )
        except GoogleAuthError as exc:
            return auth_error_result(exc)

        return {
            "ok": True,
            "event": format_event_summary(created),
            "html_link": created.get("htmlLink", ""),
        }

    async def handle_update_calendar_event(
        args: dict[str, Any], ctx: ToolContext
    ) -> dict[str, Any]:
        event_id = str(args.get("event_id", "")).strip()
        if not event_id:
            return {"ok": False, "error": "event_id is required."}

        patch: dict[str, Any] = {}
        if args.get("summary"):
            patch["summary"] = str(args["summary"]).strip()
        if args.get("description") is not None:
            patch["description"] = str(args["description"]).strip()
        if args.get("location") is not None:
            patch["location"] = str(args["location"]).strip()
        try:
            if args.get("start_iso"):
                patch["start"] = {
                    "dateTime": normalize_iso_datetime(
                        str(args["start_iso"]), ctx.settings.tz
                    ),
                    "timeZone": ctx.settings.timezone_name,
                }
            if args.get("end_iso"):
                patch["end"] = {
                    "dateTime": normalize_iso_datetime(
                        str(args["end_iso"]), ctx.settings.tz
                    ),
                    "timeZone": ctx.settings.timezone_name,
                }
        except ValueError as exc:
            return {"ok": False, "error": f"Invalid ISO datetime: {exc}"}

        if not patch:
            return {"ok": False, "error": "No fields provided to update."}

        try:
            updated = await run_google_call(
                ctx.settings,
                "calendar",
                "v3",
                lambda svc: (
                    svc.events()
                    .patch(calendarId="primary", eventId=event_id, body=patch)
                    .execute()
                ),
                service_factory=service_factory,
            )
        except GoogleAuthError as exc:
            return auth_error_result(exc)

        return {"ok": True, "event": format_event_summary(updated)}

    async def handle_delete_calendar_event(
        args: dict[str, Any], ctx: ToolContext
    ) -> dict[str, Any]:
        event_id = str(args.get("event_id", "")).strip()
        if not event_id:
            return {"ok": False, "error": "event_id is required."}
        try:
            await run_google_call(
                ctx.settings,
                "calendar",
                "v3",
                lambda svc: svc.events().delete(calendarId="primary", eventId=event_id).execute(),
                service_factory=service_factory,
            )
        except GoogleAuthError as exc:
            return auth_error_result(exc)
        return {
            "ok": True,
            "message": t(ctx.settings.bot_language, "cal_deleted", event_id=event_id),
        }

    def describe_delete_event(args: dict[str, Any]) -> str:
        event_id = str(args.get("event_id", "")).strip()
        summary = str(args.get("event_summary", "")).strip()
        label = f"{summary} (`{event_id}`)" if summary else f"`{event_id}`"
        return t(lang, "cal_delete_confirm", label=label)

    registry.register(
        ToolSpec(
            name="list_calendar_events",
            description="List Google Calendar events in an ISO/date interval.",
            parameters={
                "type": "object",
                "properties": {
                    "start_iso": {"type": "string", "description": "Start ISO or YYYY-MM-DD."},
                    "end_iso": {"type": "string", "description": "End ISO or YYYY-MM-DD."},
                    "query": {"type": "string", "description": "Optional text filter."},
                },
                "required": ["start_iso", "end_iso"],
            },
            risk_tier=RiskTier.READ,
            handler=handle_list_calendar_events,
        )
    )

    registry.register(
        ToolSpec(
            name="create_calendar_event",
            description="Create a primary Google Calendar event.",
            parameters={
                "type": "object",
                "properties": {
                    "summary": {"type": "string", "description": "Title."},
                    "start_iso": {"type": "string", "description": "Start ISO 8601."},
                    "end_iso": {"type": "string", "description": "End ISO 8601."},
                    "description": {"type": "string", "description": "Notes."},
                    "location": {"type": "string", "description": "Location."},
                },
                "required": ["summary", "start_iso", "end_iso"],
            },
            risk_tier=RiskTier.SAFE_WRITE,
            handler=handle_create_calendar_event,
        )
    )

    registry.register(
        ToolSpec(
            name="update_calendar_event",
            description="Patch a Google Calendar event by event_id.",
            parameters={
                "type": "object",
                "properties": {
                    "event_id": {"type": "string", "description": "Event ID."},
                    "summary": {"type": "string", "description": "Title."},
                    "start_iso": {"type": "string", "description": "Start ISO 8601."},
                    "end_iso": {"type": "string", "description": "End ISO 8601."},
                    "description": {"type": "string", "description": "Notes."},
                    "location": {"type": "string", "description": "Location."},
                },
                "required": ["event_id"],
            },
            risk_tier=RiskTier.SAFE_WRITE,
            handler=handle_update_calendar_event,
        )
    )

    registry.register(
        ToolSpec(
            name="delete_calendar_event",
            description="Delete a Google Calendar event (button confirmation required).",
            parameters={
                "type": "object",
                "properties": {
                    "event_id": {"type": "string", "description": "Event ID."},
                    "event_summary": {"type": "string", "description": "Title for prompt."},
                },
                "required": ["event_id"],
            },
            risk_tier=RiskTier.CONFIRMED,
            handler=handle_delete_calendar_event,
            describe_confirmation=describe_delete_event,
        )
    )

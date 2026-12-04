"""Zero-token Google Workspace data collector for the Morning Daily Digest."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time
from typing import Any

from config import Settings, sanitize_error
from tools.google.auth import (
    GoogleAuthError,
    ServiceFactory,
    build_google_service,
    get_credentials,
    is_google_workspace_configured,
)
from tools.google.calendar import format_event_summary
from tools.google.gmail import headers_map

logger = logging.getLogger(__name__)


async def fetch_workspace_digest_summary(
    settings: Settings,
    now_local: datetime,
    service_factory: ServiceFactory | None = None,
) -> dict[str, Any]:
    """Fetch today's Calendar events, open Google Tasks, and unread Gmail summary."""
    if not is_google_workspace_configured(settings):
        return {"available": False}

    try:
        creds = await get_credentials(settings)
    except GoogleAuthError as exc:
        return {"available": False, "auth_error": str(exc)}

    factory = service_factory or build_google_service
    day_start = datetime.combine(now_local.date(), time(0, 0, 0), tzinfo=settings.tz).isoformat()
    day_end = datetime.combine(now_local.date(), time(23, 59, 59), tzinfo=settings.tz).isoformat()

    def _collect() -> dict[str, Any]:
        events_out: list[dict[str, Any]] = []
        tasks_out: list[dict[str, Any]] = []
        emails_out: list[dict[str, str]] = []
        unread_count = 0

        try:
            cal = factory("calendar", "v3", creds)
            resp = (
                cal.events()
                .list(
                    calendarId="primary",
                    timeMin=day_start,
                    timeMax=day_end,
                    singleEvents=True,
                    orderBy="startTime",
                    maxResults=10,
                )
                .execute()
            )
            events_out = [format_event_summary(ev) for ev in resp.get("items", [])]
        except Exception as exc:
            logger.warning(
                "Digest Calendar fetch failed: %s",
                sanitize_error(exc, settings.secret_values),
            )

        try:
            tasks_svc = factory("tasks", "v1", creds)
            resp = (
                tasks_svc.tasks()
                .list(tasklist="@default", showCompleted=False, maxResults=15)
                .execute()
            )
            today_str = now_local.date().isoformat()
            for item in resp.get("items", []):
                due_raw = item.get("due", "")
                due_date = due_raw[:10] if due_raw else ""
                if not due_date or due_date <= today_str:
                    tasks_out.append(
                        {
                            "id": item.get("id", ""),
                            "title": item.get("title", ""),
                            "due": due_date,
                        }
                    )
        except Exception as exc:
            logger.warning(
                "Digest Tasks fetch failed: %s",
                sanitize_error(exc, settings.secret_values),
            )

        try:
            gmail = factory("gmail", "v1", creds)
            resp = (
                gmail.users()
                .messages()
                .list(
                    userId="me",
                    q="is:unread -category:promotions -category:social",
                    maxResults=5,
                )
                .execute()
            )
            unread_count = int(resp.get("resultSizeEstimate", 0) or 0)
            for meta in resp.get("messages", [])[:5]:
                detail = (
                    gmail.users()
                    .messages()
                    .get(
                        userId="me",
                        id=meta["id"],
                        format="metadata",
                        metadataHeaders=["From", "Subject", "Date"],
                    )
                    .execute()
                )
                hdrs = headers_map(detail.get("payload", {}).get("headers", []))
                emails_out.append(
                    {
                        "from": hdrs.get("from", "(unknown)"),
                        "subject": hdrs.get("subject", "(no subject)"),
                    }
                )
            unread_count = max(unread_count, len(emails_out))
        except Exception as exc:
            logger.warning(
                "Digest Gmail fetch failed: %s",
                sanitize_error(exc, settings.secret_values),
            )

        return {
            "available": True,
            "events": events_out,
            "tasks": tasks_out[:10],
            "unread_emails": emails_out,
            "unread_count": unread_count,
        }

    return await asyncio.to_thread(_collect)

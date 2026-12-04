"""Persistent SQLite reminders and configurable Morning Daily Digest via PTB JobQueue."""

from __future__ import annotations

import logging
from datetime import datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from telegram.ext import Application, ContextTypes, JobQueue

from config import DEFAULT_OBSIDIAN_QUICK_TASKS_PATH, Settings, sanitize_error
from core.db import Database, ReminderRecord
from core.i18n import t
from core.registry import RiskTier, ToolContext, ToolRegistry, ToolSpec
from core.telegram_utils import send_safe_message
from tools.google_workspace import fetch_workspace_digest_summary
from tools.obsidian import github_get_file
from tools.vm_monitor import read_vm_metrics

logger = logging.getLogger(__name__)


def parse_due_datetime(raw: str, tz: ZoneInfo) -> datetime:
    """Parse an ISO 8601 timestamp and normalize it to the configured local timezone."""
    dt = datetime.fromisoformat(raw.strip())
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def _job_name(reminder_id: int) -> str:
    return f"reminder_{reminder_id}"


def _next_recurrence(due: datetime, recurrence: str | None) -> datetime | None:
    if recurrence == "daily":
        return due + timedelta(days=1)
    if recurrence == "weekly":
        return due + timedelta(days=7)
    return None


def schedule_reminder_job(
    job_queue: JobQueue | None,
    reminder: ReminderRecord,
    tz: ZoneInfo,
    overdue: bool = False,
) -> None:
    """Register or replace a one-shot PTB job for a persistent reminder."""
    if job_queue is None:
        return

    name = _job_name(reminder.id)
    for existing in job_queue.get_jobs_by_name(name):
        existing.schedule_removal()

    due_dt = parse_due_datetime(reminder.due_at, tz)
    when: datetime | int = 2 if overdue else due_dt
    job_queue.run_once(
        fire_reminder_callback,
        when=when,
        chat_id=reminder.chat_id,
        name=name,
        data={"reminder_id": reminder.id, "overdue": overdue},
    )


async def fire_reminder_callback(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send reminder notification and update SQLite (or reschedule if recurring)."""
    job = context.job
    assert job is not None
    data = dict(job.data or {})
    reminder_id = int(data["reminder_id"])
    overdue = bool(data.get("overdue", False))

    db: Database = context.application.bot_data["db"]
    settings: Settings = context.application.bot_data["settings"]

    reminder = await db.get_reminder(reminder_id)
    if reminder is None or reminder.status != "pending":
        return

    lang = settings.bot_language
    prefix = t(lang, "reminder_overdue") if overdue else t(lang, "reminder_now")
    await send_safe_message(
        context.bot,
        f"{prefix}\n{reminder.text}",
        chat_id=reminder.chat_id,
    )

    now_iso = datetime.now(timezone.utc).isoformat()
    due_dt = parse_due_datetime(reminder.due_at, settings.tz)
    next_due = _next_recurrence(due_dt, reminder.recurrence)
    if next_due is not None:
        now_local = datetime.now(settings.tz)
        while next_due <= now_local:
            step = _next_recurrence(next_due, reminder.recurrence)
            assert step is not None
            next_due = step
        await db.reschedule_reminder(reminder.id, next_due.isoformat(), fired_at=now_iso)
        updated = await db.get_reminder(reminder.id)
        if updated is not None:
            schedule_reminder_job(context.job_queue, updated, settings.tz, overdue=False)
    else:
        await db.update_reminder_status(reminder.id, status="sent", fired_at=now_iso)


async def build_morning_digest_text(
    db: Database,
    settings: Settings,
    http_client: httpx.AsyncClient,
    now_local: datetime | None = None,
) -> str:
    """Build the 0-token daily briefing from SQLite, Obsidian, Google Workspace, and VM."""
    now = now_local or datetime.now(settings.tz)
    today = now.date()
    lang = settings.bot_language

    pending = await db.list_reminders(chat_id=settings.allowed_user_id, status="pending")
    today_reminders: list[str] = []
    for rem in pending:
        due = parse_due_datetime(rem.due_at, settings.tz)
        if due.date() <= today:
            today_reminders.append(f"• `{due.strftime('%H:%M')}` — {rem.text} (ID #{rem.id})")

    quick_tasks_path = settings.obsidian_quick_tasks_path or DEFAULT_OBSIDIAN_QUICK_TASKS_PATH
    open_tasks: list[str] = []
    try:
        content, _ = await github_get_file(http_client, settings, quick_tasks_path)
        if content:
            for line in content.splitlines():
                stripped = line.strip()
                if stripped.startswith("- [ ] "):
                    open_tasks.append(f"• {stripped[6:]}")
    except Exception as exc:
        logger.warning(
            "Digest could not fetch %s: %s",
            quick_tasks_path,
            sanitize_error(exc, settings.secret_values),
        )

    lines = [t(lang, "digest_title", date=now.strftime("%d.%m.%Y"))]
    if today_reminders:
        lines.append(t(lang, "digest_reminders_hdr"))
        lines.extend(today_reminders[:10])
    else:
        lines.append(t(lang, "digest_reminders_empty"))

    if open_tasks:
        lines.append(t(lang, "digest_tasks_hdr"))
        lines.extend(open_tasks[:10])
    else:
        lines.append(t(lang, "digest_tasks_empty"))

    workspace = await fetch_workspace_digest_summary(settings, now)
    if workspace.get("available"):
        events = workspace.get("events") or []
        if events:
            lines.append(t(lang, "digest_cal_hdr"))
            for ev in events[:10]:
                start_raw = ev.get("start", "")
                time_part = (
                    start_raw[11:16] if "T" in start_raw else t(lang, "digest_cal_allday")
                )
                lines.append(f"• `{time_part}` — {ev.get('summary', '')}")
        else:
            lines.append(t(lang, "digest_cal_empty"))

        g_tasks = workspace.get("tasks") or []
        if g_tasks:
            lines.append(t(lang, "digest_gtasks_hdr"))
            for task in g_tasks[:10]:
                due = (
                    t(lang, "digest_gtasks_due", due=task["due"])
                    if task.get("due")
                    else ""
                )
                lines.append(f"• {task.get('title', '')}{due}")

        emails = workspace.get("unread_emails") or []
        unread_count = int(workspace.get("unread_count", 0) or 0)
        if emails:
            lines.append(t(lang, "digest_gmail_hdr", count=unread_count))
            for mail in emails[:5]:
                sender = mail.get("from", "").split("<")[0].strip().strip('"') or mail.get(
                    "from", ""
                )
                lines.append(f"• {mail.get('subject', '')} — _{sender}_")
    elif workspace.get("auth_error"):
        lines.append(t(lang, "digest_gws_reauth"))

    metrics = read_vm_metrics()
    ram_pct = metrics.get("ram_used_percent")
    disk_pct = metrics.get("disk_used_percent")
    if (ram_pct is not None and ram_pct >= 85.0) or (disk_pct is not None and disk_pct >= 85.0):
        lines.append(t(lang, "digest_vm_alert", ram_pct=ram_pct, disk_pct=disk_pct))

    return "\n".join(lines)


async def send_morning_digest(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send daily morning briefing (0 Gemini tokens) via safe Telegram sender."""
    db: Database = context.application.bot_data["db"]
    settings: Settings = context.application.bot_data["settings"]
    http_client: httpx.AsyncClient = context.application.bot_data["http_client"]

    text = await build_morning_digest_text(db=db, settings=settings, http_client=http_client)
    await send_safe_message(context.bot, text, chat_id=settings.allowed_user_id)


async def rehydrate_reminders(
    app: Application, db: Database, settings: Settings
) -> None:
    """Reload pending reminders from SQLite and schedule the daily morning digest."""
    if app.job_queue is None:
        logger.warning("JobQueue is not available; reminders will not be scheduled.")
        return

    now_local = datetime.now(settings.tz)
    pending = await db.list_reminders(status="pending")
    for rem in pending:
        due = parse_due_datetime(rem.due_at, settings.tz)
        overdue = due <= now_local
        schedule_reminder_job(app.job_queue, rem, settings.tz, overdue=overdue)

    for old in app.job_queue.get_jobs_by_name("daily_morning_digest"):
        old.schedule_removal()

    digest_time = time(
        hour=settings.digest_hour,
        minute=settings.digest_minute,
        tzinfo=settings.tz,
    )
    app.job_queue.run_daily(
        send_morning_digest,
        time=digest_time,
        chat_id=settings.allowed_user_id,
        name="daily_morning_digest",
    )
    logger.info(
        "Rehydrated %d pending reminders; daily digest scheduled at %02d:%02d (%s).",
        len(pending),
        settings.digest_hour,
        settings.digest_minute,
        settings.timezone_name,
    )


# ----------------------------------------------------------------------
# Tool handlers
# ----------------------------------------------------------------------


async def _handle_create_reminder(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    text = str(args.get("text", "")).strip()
    due_raw = str(args.get("due_at", "")).strip()
    recurrence_raw = args.get("recurrence")
    recurrence = str(recurrence_raw).strip().lower() if recurrence_raw else None
    if recurrence not in {None, "daily", "weekly"}:
        return {"ok": False, "error": "recurrence must be null, 'daily', or 'weekly'."}
    if not text or not due_raw:
        return {"ok": False, "error": "Both text and due_at are required."}

    try:
        due_dt = parse_due_datetime(due_raw, ctx.settings.tz)
    except ValueError:
        return {"ok": False, "error": f"Invalid ISO 8601 due_at: '{due_raw}'."}

    if due_dt <= datetime.now(ctx.settings.tz):
        return {"ok": False, "error": "due_at must be in the future."}

    rec = await ctx.db.create_reminder(
        chat_id=ctx.chat_id,
        text=text,
        due_at=due_dt.isoformat(),
        recurrence=recurrence,
    )
    schedule_reminder_job(ctx.job_queue, rec, ctx.settings.tz, overdue=False)
    return {
        "ok": True,
        "reminder_id": rec.id,
        "text": rec.text,
        "due_at": rec.due_at,
        "recurrence": rec.recurrence,
    }


async def _handle_list_reminders(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    rows = await ctx.db.list_reminders(chat_id=ctx.chat_id, status="pending")
    return {
        "ok": True,
        "reminders": [
            {
                "id": r.id,
                "text": r.text,
                "due_at": r.due_at,
                "recurrence": r.recurrence,
            }
            for r in rows
        ],
    }


async def _handle_cancel_reminder(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    try:
        reminder_id = int(args.get("reminder_id", 0))
    except (TypeError, ValueError):
        return {"ok": False, "error": "reminder_id must be an integer."}

    updated = await ctx.db.update_reminder_status(
        reminder_id, status="cancelled", chat_id=ctx.chat_id
    )
    if not updated:
        return {"ok": False, "error": f"Reminder #{reminder_id} not found."}

    if ctx.job_queue is not None:
        for job in ctx.job_queue.get_jobs_by_name(_job_name(reminder_id)):
            job.schedule_removal()

    return {"ok": True, "cancelled_id": reminder_id}


def register_reminder_tools(registry: ToolRegistry) -> None:
    """Register persistent reminder tools."""
    registry.register(
        ToolSpec(
            name="create_reminder",
            description="Schedule a persistent reminder in SQLite + Telegram JobQueue.",
            parameters={
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Reminder message."},
                    "due_at": {
                        "type": "string",
                        "description": "Future ISO 8601 timestamp with timezone offset.",
                    },
                    "recurrence": {
                        "type": "string",
                        "enum": ["daily", "weekly"],
                        "description": "Optional recurrence interval.",
                    },
                },
                "required": ["text", "due_at"],
            },
            risk_tier=RiskTier.SAFE_WRITE,
            handler=_handle_create_reminder,
        )
    )

    registry.register(
        ToolSpec(
            name="list_reminders",
            description="List all active pending reminders for the user.",
            parameters={"type": "object", "properties": {}},
            risk_tier=RiskTier.READ,
            handler=_handle_list_reminders,
        )
    )

    registry.register(
        ToolSpec(
            name="cancel_reminder",
            description="Cancel an active reminder by its numeric ID.",
            parameters={
                "type": "object",
                "properties": {
                    "reminder_id": {"type": "integer", "description": "Reminder ID to cancel."},
                },
                "required": ["reminder_id"],
            },
            risk_tier=RiskTier.SAFE_WRITE,
            handler=_handle_cancel_reminder,
        )
    )

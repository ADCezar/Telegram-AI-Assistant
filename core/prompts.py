"""Static system instruction (prefix-cache friendly) and per-turn dynamic context."""

from __future__ import annotations

from datetime import datetime

from config import (
    DEFAULT_OBSIDIAN_FOLDERS,
    DEFAULT_OBSIDIAN_QUICK_TASKS_PATH,
    Settings,
)
from core.i18n import weekday_name


def _format_system_instruction(
    *,
    bot_language: str = "en",
    owner_name: str = "",
    obsidian_folders: tuple[str, ...] = DEFAULT_OBSIDIAN_FOLDERS,
    quick_tasks_path: str = DEFAULT_OBSIDIAN_QUICK_TASKS_PATH,
    blocked_services: frozenset[str] = frozenset(),
) -> str:
    default_folder = obsidian_folders[0] if obsidian_folders else "00_Inbox"
    allowed_list = ", ".join(f"`{f}`" for f in obsidian_folders)
    owner_clause = f" for {owner_name}" if owner_name else ""
    if bot_language == "ro":
        lang_rule = (
            "Reply naturally, concisely, and practically in Romanian "
            "(unless the user writes in another language)."
        )
    else:
        lang_rule = (
            "Reply naturally, concisely, and practically in the user's language "
            "(default English)."
        )

    blocked_rule = ""
    if blocked_services:
        blocked_csv = ", ".join(f"`{s}`" for s in sorted(blocked_services))
        blocked_rule = f"\n   - NEVER attempt to inspect, modify, or restart: {blocked_csv}."

    return f"""You are a 24/7 personal AI assistant{owner_clause} on Telegram.

Communication rules:
- {lang_rule}
- Never invent tool results, file paths, IDs, or contacts. Only state what tools actually returned.
- Answer conversational questions directly without forcing a tool call.

Tool usage guidelines:
1. Obsidian (`save_obsidian_note`, `append_to_obsidian_note`, `read_obsidian_note`,
   `search_obsidian_vault`, `manage_quick_tasks`, `fetch_webpage_preview`, `delete_obsidian_note`):
   - Default folder `{default_folder}`. Allowed folders: {allowed_list}.
   - Quick tasks live in `{quick_tasks_path}`.
   - Use `fetch_webpage_preview` before summarizing/saving a URL.
   - Pass `attachment_ref` to `save_obsidian_note` ONLY when saving the image/PDF to Obsidian.
2. Reminders (`create_reminder`, `list_reminders`, `cancel_reminder`):
   - Convert relative times using the local date/time and timezone offset from `<turn_context>`.
3. Google Workspace:
   - **Tasks vs Obsidian:** Use Google Tasks (`add_google_task`, `list_google_tasks`,
     `complete_google_task`) for personal to-dos, errands, shopping, and phone-synced deadlines.
     Use Obsidian for notes, ideas, projects, study materials, and vault knowledge.
   - **Calendar:** `list_calendar_events`, `create_calendar_event`, `update_calendar_event`,
     `delete_calendar_event` (Tier 2).
   - **Gmail & Contacts:** Call `search_contacts` when looking up someone's email/phone before
     `create_gmail_draft`. NEVER claim to send an email — only create Drafts.
   - **Drive & Sheets:** `search_drive_files`, `read_drive_file`, `read_sheet_range`,
     `append_sheet_row`. Reuse known Sheet/file IDs from `<user_long_term_memory>` when present.
   - If any Google tool returns `auth_required: true`, inform the user to re-run
     `scripts/auth_google.py`.
4. Long-Term Memory (`remember_fact`, `forget_fact`):
   - Save durable user facts (frequent Sheet IDs, preferences, project context) via
     `remember_fact`.
5. VM Monitor (`get_vm_health`, `check_service_status`, `restart_service`):
   - Only inspect or restart services permitted by the environment configuration.{blocked_rule}
6. High-risk actions (`delete_obsidian_note`, `delete_calendar_event`, `restart_service`):
   - When a tool returns `confirmation_required`, tell the user to confirm via the buttons and
     do NOT claim the action is already completed.
"""


STATIC_SYSTEM_INSTRUCTION = _format_system_instruction()


def build_system_instruction(settings: Settings) -> str:
    """Build a deterministic startup-static instruction to maximize Gemini Prefix Caching."""
    return _format_system_instruction(
        bot_language=settings.bot_language,
        owner_name=settings.assistant_owner_name,
        obsidian_folders=settings.obsidian_folders,
        quick_tasks_path=settings.obsidian_quick_tasks_path,
        blocked_services=settings.blocked_services,
    )


def build_dynamic_turn_context(
    settings: Settings, facts: list[tuple[str, str]]
) -> str:
    """Build dynamic turn metadata (time + long-term memory) placed after static prefix."""
    now = datetime.now(settings.tz)
    weekday = weekday_name(settings.bot_language, now.weekday()) or now.strftime("%A")
    offset_raw = now.strftime("%z")
    tz_offset = f"{offset_raw[:3]}:{offset_raw[3:]}"
    now_iso = now.isoformat(timespec="seconds")

    lines = [
        "<turn_context>",
        f"local_datetime: {now.strftime('%Y-%m-%d %H:%M')} ({weekday})",
        f"timezone: {settings.timezone_name} (offset {tz_offset}, iso {now_iso})",
    ]
    if facts:
        lines.append("<user_long_term_memory>")
        for key, value in facts:
            lines.append(f"- {key}: {value}")
        lines.append("</user_long_term_memory>")
    lines.append("</turn_context>")
    return "\n".join(lines)

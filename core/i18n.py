"""Bilingual ('en' / 'ro') UI localization catalog for Telegram-AI-Assistant."""

from __future__ import annotations

WEEKDAYS: dict[str, dict[int, str]] = {
    "en": {
        0: "Monday",
        1: "Tuesday",
        2: "Wednesday",
        3: "Thursday",
        4: "Friday",
        5: "Saturday",
        6: "Sunday",
    },
    "ro": {
        0: "luni",
        1: "marți",
        2: "miercuri",
        3: "joi",
        4: "vineri",
        5: "sâmbătă",
        6: "duminică",
    },
}

STRINGS: dict[str, dict[str, str]] = {
    "en": {
        "cmd_desc_help": "Quick guide and examples by category",
        "cmd_desc_status": "Bot status, daily/monthly tokens, Google & VM",
        "cmd_desc_model": "Select active Gemini model",
        "cmd_desc_digest": "Send daily digest now (0 tokens)",
        "cmd_desc_reset": "Clear short-term history (keeps long-term facts)",
        "cmd_desc_t": "Quickly add a task to Obsidian Quick Tasks",
        "start_msg": (
            "Your 24/7 personal AI assistant is active.\n"
            "You can chat naturally using text, voice messages, photos, or PDFs.\n\n"
            "Capabilities:\n"
            "• *Obsidian:* notes/photos/PDFs, search, URL summaries, and `{quick_tasks}`.\n"
            "• *Google Workspace:* Calendar, Tasks, Gmail (Drafts), Contacts, Drive, and Sheets.\n"
            "• *Memory & Reminders:* long-term facts, reminders, and `/digest` at "
            "`{digest_time}` ({timezone}).\n"
            "• *VM Monitor:* RAM/disk/systemd status on demand.\n\n"
            "Commands: `/help`, `/status`, `/model`, `/digest`, `/t <task>`, `/reset`.\n"
            "For a single complex message you can prefix `@neon <message>`."
        ),
        "help_msg": (
            "*Quick Guide — Capabilities:*\n\n"
            "📓 *Obsidian (notes, projects, URLs)*\n"
            "• _\"Save a summary of this PDF / link to my notes folder\"_\n"
            "• _\"Search Obsidian for notes about roadmap\"_\n"
            "• `/t Buy USB-C cable` → appends directly to `{quick_tasks}`\n\n"
            "📅 *Google Calendar*\n"
            "• _\"What's on my calendar this week?\"_\n"
            "• _\"Schedule a team sync tomorrow 14:00-15:30\"_\n\n"
            "✅ *Google Tasks*\n"
            "• _\"Add to Google Tasks: pay rent by Dec 1\"_\n"
            "• _\"List my tasks and mark task X as done\"_\n\n"
            "✉️ *Gmail & Contacts (drafts only, no auto-send)*\n"
            "• _\"Find Alex's email in contacts and create a draft\"_\n"
            "• _\"Show my latest 5 important unread emails\"_\n\n"
            "📁 *Google Drive & Sheets*\n"
            "• _\"Find my budget file in Drive and read it\"_\n"
            "• _\"Append to expenses sheet: 12 USD coffee today\"_\n\n"
            "🧠 *Long-Term Memory & Reminders*\n"
            "• _\"Remember that my expenses sheet ID is ...\"_\n"
            "• _\"Remind me in 20 min to check the oven\"_ | `/digest`\n\n"
            "🖥️ *VM & Models*\n"
            "• _\"How are VM RAM and service status looking?\"_\n"
            "• `/status`, `/model`, `@neon <message>`, `/reset`"
        ),
        "task_usage": "Usage: `/t Buy USB-C cable`",
        "task_tool_unavailable": "Quick Tasks tool is unavailable.",
        "task_added": "Task added to `{quick_tasks}`:\n`- [ ] {task_text}`",
        "task_add_failed": "Could not add task: {error}",
        "task_save_error": "Error saving task: {error}",
        "model_reset_btn": "↩️ Reset to default (.env)",
        "model_reset_ok": "Active model reset to `.env` default: `{model}`.",
        "model_unknown": "Unknown model: `{arg}`.\nValid options: {aliases}, `default`.",
        "model_set_ok": (
            "Active model set to `{model}`.\n"
            "Use `/model default` to revert or `@neon ...` for a single message."
        ),
        "model_source_manual": "manual override",
        "model_source_default": "default from `.env`",
        "model_none": "none",
        "model_menu": (
            "*Active model:* `{active_model}` ({source_note})\n"
            "*Auto-fallback:* {fallback_str}\n"
            "*One-shot:* prefix `@neon <message>` or `@carbon <message>` for a single turn.\n\n"
            "Choose persistent model:"
        ),
        "model_invalid_selection": "Invalid selection.",
        "model_switched": (
            "✅ Active model switched to `{model}`.\n"
            "It will be used for upcoming messages (with automatic 503/429/timeout fallback)."
        ),
        "usage_zero": "• *Tokens {label}:* `0`",
        "usage_summary": "• *Tokens {label}:* `{total}`\n  {parts}",
        "usage_today_label": "today",
        "usage_month_label": "this month",
        "status_manual": " (manual)",
        "status_default": " (default)",
        "gws_connected": "connected",
        "gws_unconfigured": "not configured",
        "status_msg": (
            "*Online*\n"
            "• Active model: `{active_model}`{model_note}\n"
            "• Fallback: `{fallback_line}`\n"
            "• Vault: `{github_repo}` (`{github_branch}`)\n"
            "• Google Workspace: `{gws_status}` | Saved facts: `{facts_count}`\n"
            "• Daily digest: `{digest_time}` ({timezone})\n"
            "{today_usage}\n"
            "{month_usage}\n"
            "• RAM: `{ram_line}` | Swap: `{swap_line}`\n"
            "• Free disk: `{disk_free} GiB`"
        ),
        "reset_ok": (
            "Short-term conversation memory cleared "
            "(long-term facts, reminders, and selected model were preserved)."
        ),
        "media_download_error": "Could not download file: {error}",
        "unsupported_input": "Currently I process text, voice messages, photos, and PDF documents.",
        "confirm_required_header": "⚠️ *Confirmation required:*\n{summary}",
        "turn_failed": "Processing error: {error}",
        "done_fallback": "Done.",
        "confirm_pending_fallback": "Please confirm or cancel the pending action below.",
        "usage_warning": "⚠️ _Daily token usage: {today_total} (threshold {threshold})._",
        "confirm_btn": "✅ Confirm",
        "cancel_btn": "❌ Cancel",
        "confirm_cancelled": "❌ Action cancelled.",
        "confirm_expired_or_done": "Action has expired or was already processed.",
        "confirm_unknown": "Unknown action.",
        "confirm_not_found": "Confirmation request not found.",
        "confirm_already_used": "This confirmation was already processed.",
        "confirm_expired": "Confirmation request expired (5-minute TTL).",
        "confirm_tool_missing": "Tool `{tool_name}` is no longer available.",
        "confirm_exec_error": "❌ Error executing `{tool_name}`: {error}",
        "confirm_rejected_default": "Operation rejected.",
        "confirm_executed": "✅ Executed: {summary}",
        "confirm_default_summary": "Confirm executing tool `{tool_name}`?",
        "media_too_large": "File ({label}) exceeds the maximum {limit_mb} MB limit.",
        "media_fallback_prompt": "Analyze the attached file and help me based on its content.",
        "reminder_overdue": "⏰ [Overdue] *Reminder:*",
        "reminder_now": "⏰ *Reminder:*",
        "digest_title": "☀️ *Good morning! Daily Digest for {date}*",
        "digest_reminders_hdr": "\n*Reminders today:*",
        "digest_reminders_empty": "\n*Reminders today:* none scheduled.",
        "digest_tasks_hdr": "\n*Open Quick Tasks (Obsidian):*",
        "digest_tasks_empty": "\n*Quick Tasks:* all done.",
        "digest_cal_hdr": "\n*Google Calendar today:*",
        "digest_cal_empty": "\n*Google Calendar today:* no events.",
        "digest_cal_allday": "All day",
        "digest_gtasks_hdr": "\n*Active / Due Google Tasks:*",
        "digest_gtasks_due": " *(due {due})*",
        "digest_gmail_hdr": "\n*Important unread Gmail ({count}):*",
        "digest_gws_reauth": (
            "\n⚠️ *Google Workspace:* re-authentication required (`data/token.json`)."
        ),
        "digest_vm_alert": "\n⚠️ *VM Alert:* RAM `{ram_pct}%` | Disk `{disk_pct}%`",
        "gauth_missing": (
            "Google Workspace is not authenticated (`data/token.json` missing). "
            "Run `python scripts/auth_google.py` locally and copy the token to your server."
        ),
        "gauth_invalid": (
            "File `data/token.json` is invalid. "
            "Re-authenticate using `python scripts/auth_google.py`."
        ),
        "gauth_revoked": (
            "Google token expired or was revoked. "
            "Run `python scripts/auth_google.py` and update `data/token.json`."
        ),
        "gauth_no_refresh": (
            "Google token has no valid `refresh_token`. "
            "Re-run login with `python scripts/auth_google.py`."
        ),
        "drive_too_large": "File exceeds the 5 MB download limit.",
        "drive_unsupported": "Unsupported file type for reading: {mime}",
        "obsidian_deleted": "File `{path}` was deleted from the vault.",
        "obsidian_delete_confirm": "Delete file `{path}` from the Obsidian repository?",
        "cal_deleted": "Event `{event_id}` was deleted from Google Calendar.",
        "cal_delete_confirm": "Delete event {label} from Google Calendar?",
        "vm_restarting": (
            "Gracefully stopping `{service}` — `systemd` (Restart=always) "
            "will restart it automatically in ~5 seconds."
        ),
        "vm_restart_confirm": (
            "Restart service `{service}` (graceful stop + automatic systemd restart)?"
        ),
    },
    "ro": {
        "cmd_desc_help": "Ghid rapid și exemple pe categorii",
        "cmd_desc_status": "Stare bot, tokeni azi/lună, Google & VM",
        "cmd_desc_model": "Alege modelul Gemini activ",
        "cmd_desc_digest": "Trimite digest-ul zilnic acum (0 tokeni)",
        "cmd_desc_reset": "Șterge istoricul scurt (păstrează faptele)",
        "cmd_desc_t": "Adaugă rapid un task în Obsidian Quick Tasks",
        "start_msg": (
            "Asistentul personal 24/7 este activ.\n"
            "Poți vorbi natural cu mine prin text, mesaje vocale, poze sau PDF-uri.\n\n"
            "Ce pot face:\n"
            "• *Obsidian:* notițe/poze/PDF-uri, căutare, rezumate URL și `{quick_tasks}`.\n"
            "• *Google Workspace:* Calendar, Tasks, Gmail (Draft-uri), Contacts, Drive și Sheets.\n"
            "• *Memorie & Remindere:* fapte pe termen lung, remindere și `/digest` la "
            "`{digest_time}` ({timezone}).\n"
            "• *VM Monitor:* status RAM/disc/servicii la cerere.\n\n"
            "Comenzi: `/help`, `/status`, `/model`, `/digest`, `/t <task>`, `/reset`.\n"
            "Pentru un singur mesaj complex poți folosi `@neon <mesaj>`."
        ),
        "help_msg": (
            "*Ghid rapid — Ce știu să fac:*\n\n"
            "📓 *Obsidian (notițe, proiecte, URL-uri)*\n"
            "• _„Salvează în folderul de notițe rezumatul acestui PDF / link”_\n"
            "• _„Caută în Obsidian notițele despre roadmap”_\n"
            "• `/t Cumpără cablu USB-C` → adaugă direct în `{quick_tasks}`\n\n"
            "📅 *Google Calendar*\n"
            "• _„Ce am în calendar săptămâna asta?”_\n"
            "• _„Pune mâine de la 14:00 la 15:30 ședință echipă”_\n\n"
            "✅ *Google Tasks (to-do-uri personale / telefon)*\n"
            "• _„Adaugă în Google Tasks: plătește chiria până pe 1 dec”_\n"
            "• _„Ce task-uri am și marchează ca făcut task-ul X”_\n\n"
            "✉️ *Gmail & Contacts (fără auto-send)*\n"
            "• _„Caută contactul Popescu și fă un draft către el”_\n"
            "• _„Arată-mi ultimele 5 emailuri necitite importante”_\n\n"
            "📁 *Google Drive & Sheets*\n"
            "• _„Caută în Drive fișierul de buget și citește-l”_\n"
            "• _„Adaugă în sheet-ul de cheltuieli: 45 RON cafea azi”_\n\n"
            "🧠 *Memorie pe termen lung & Remindere*\n"
            "• _„Reține că sheet-ul meu de cheltuieli are ID-ul ...”_\n"
            "• _„Amintește-mi peste 20 min să scot rufele”_ | `/digest`\n\n"
            "🖥️ *VM & Modele*\n"
            "• _„Cum stă VM-ul cu RAM-ul și statusul serviciului?”_\n"
            "• `/status`, `/model`, `@neon <mesaj>`, `/reset`"
        ),
        "task_usage": "Folosire: `/t Cumpără cablu USB-C`",
        "task_tool_unavailable": "Unealta de Quick Tasks nu este disponibilă.",
        "task_added": "Task adăugat în `{quick_tasks}`:\n`- [ ] {task_text}`",
        "task_add_failed": "Nu am putut adăuga task-ul: {error}",
        "task_save_error": "Eroare la salvare task: {error}",
        "model_reset_btn": "↩️ Reset la implicit (.env)",
        "model_reset_ok": "Modelul activ a revenit la implicit (`.env`): `{model}`.",
        "model_unknown": "Model necunoscut: `{arg}`.\nOpțiuni valide: {aliases}, `default`.",
        "model_set_ok": (
            "Model activ setat pe `{model}`.\n"
            "Poți reveni cu `/model default` sau folosi `@neon ...` pentru un singur mesaj."
        ),
        "model_source_manual": "ales manual",
        "model_source_default": "implicit din `.env`",
        "model_none": "niciunul",
        "model_menu": (
            "*Model activ:* `{active_model}` ({source_note})\n"
            "*Fallback automat:* {fallback_str}\n"
            "*One-shot:* scrie `@neon <mesaj>` sau `@carbon <mesaj>` pentru un singur tur.\n\n"
            "Alege modelul persistent:"
        ),
        "model_invalid_selection": "Selecție invalidă.",
        "model_switched": (
            "✅ Model activ schimbat pe `{model}`.\n"
            "Va fi folosit pentru mesajele următoare (cu fallback automat la 503/429/timeout)."
        ),
        "usage_zero": "• *Tokeni {label}:* `0`",
        "usage_summary": "• *Tokeni {label}:* `{total}`\n  {parts}",
        "usage_today_label": "azi",
        "usage_month_label": "luna curentă",
        "status_manual": " (manual)",
        "status_default": " (implicit)",
        "gws_connected": "conectat",
        "gws_unconfigured": "neconfigurat",
        "status_msg": (
            "*Online*\n"
            "• Model activ: `{active_model}`{model_note}\n"
            "• Fallback: `{fallback_line}`\n"
            "• Vault: `{github_repo}` (`{github_branch}`)\n"
            "• Google Workspace: `{gws_status}` | Fapte salvate: `{facts_count}`\n"
            "• Digest zilnic: `{digest_time}` ({timezone})\n"
            "{today_usage}\n"
            "{month_usage}\n"
            "• RAM: `{ram_line}` | Swap: `{swap_line}`\n"
            "• Disc liber: `{disk_free} GiB`"
        ),
        "reset_ok": (
            "Memoria conversației curente a fost resetată "
            "(faptele pe termen lung, reminder-ele și modelul selectat au fost păstrate)."
        ),
        "media_download_error": "Nu am putut descărca fișierul: {error}",
        "unsupported_input": "Momentan procesez text, mesaje vocale, poze și documente PDF.",
        "confirm_required_header": "⚠️ *Confirmare necesară:*\n{summary}",
        "turn_failed": "A apărut o eroare la procesare: {error}",
        "done_fallback": "Gata.",
        "confirm_pending_fallback": "Confirmă sau anulează acțiunea de mai jos.",
        "usage_warning": "⚠️ _Consum zilnic tokeni: {today_total} (prag {threshold})._",
        "confirm_btn": "✅ Confirmă",
        "cancel_btn": "❌ Anulează",
        "confirm_cancelled": "❌ Acțiune anulată.",
        "confirm_expired_or_done": "Acțiunea a expirat sau a fost deja procesată.",
        "confirm_unknown": "Acțiune necunoscută.",
        "confirm_not_found": "Cererea de confirmare nu a fost găsită.",
        "confirm_already_used": "Această confirmare a fost deja procesată.",
        "confirm_expired": "Cererea de confirmare a expirat (TTL 5 minute).",
        "confirm_tool_missing": "Unealta `{tool_name}` nu mai este disponibilă.",
        "confirm_exec_error": "❌ Eroare la executarea `{tool_name}`: {error}",
        "confirm_rejected_default": "Operațiune respinsă.",
        "confirm_executed": "✅ Executat: {summary}",
        "confirm_default_summary": "Confirmă executarea uneltei `{tool_name}`.",
        "media_too_large": "Fișierul ({label}) depășește limita maximă de {limit_mb} MB.",
        "media_fallback_prompt": "Analizează fișierul atașat și ajută-mă în funcție de conținut.",
        "reminder_overdue": "⏰ [Întârziat] *Reminder:*",
        "reminder_now": "⏰ *Reminder:*",
        "digest_title": "☀️ *Bună dimineața! Digest pentru {date}*",
        "digest_reminders_hdr": "\n*Remindere azi:*",
        "digest_reminders_empty": "\n*Remindere azi:* niciunul programat.",
        "digest_tasks_hdr": "\n*Quick Tasks deschise (Obsidian):*",
        "digest_tasks_empty": "\n*Quick Tasks:* totul este bifat.",
        "digest_cal_hdr": "\n*Google Calendar azi:*",
        "digest_cal_empty": "\n*Google Calendar azi:* niciun eveniment.",
        "digest_cal_allday": "Toată ziua",
        "digest_gtasks_hdr": "\n*Google Tasks active/scadente:*",
        "digest_gtasks_due": " *(până pe {due})*",
        "digest_gmail_hdr": "\n*Gmail necitite importante ({count}):*",
        "digest_gws_reauth": (
            "\n⚠️ *Google Workspace:* necesită re-autentificare (`data/token.json`)."
        ),
        "digest_vm_alert": "\n⚠️ *Alertă VM:* RAM `{ram_pct}%` | Disc `{disk_pct}%`",
        "gauth_missing": (
            "Google Workspace nu este autentificat (`data/token.json` lipsește). "
            "Rulează `scripts/auth_google.py` local și copiază token-ul pe server."
        ),
        "gauth_invalid": (
            "Fișierul `data/token.json` este invalid. "
            "Refă autentificarea cu `scripts/auth_google.py`."
        ),
        "gauth_revoked": (
            "Token-ul Google a expirat sau a fost revocat. "
            "Rulează `scripts/auth_google.py` și actualizează `data/token.json`."
        ),
        "gauth_no_refresh": (
            "Token-ul Google nu are `refresh_token` valid. "
            "Refă login-ul cu `scripts/auth_google.py`."
        ),
        "drive_too_large": "Fișierul depășește limita de 5 MB.",
        "drive_unsupported": "Tip de fișier nesuportat pentru citire: {mime}",
        "obsidian_deleted": "Fișierul `{path}` a fost șters din vault.",
        "obsidian_delete_confirm": "Șterg fișierul `{path}` din repo-ul Obsidian?",
        "cal_deleted": "Evenimentul `{event_id}` a fost șters din Google Calendar.",
        "cal_delete_confirm": "Șterg evenimentul {label} din Google Calendar?",
        "vm_restarting": (
            "Opresc controlat procesul `{service}` — `systemd` (Restart=always) "
            "îl va reporni automat în ~5 secunde."
        ),
        "vm_restart_confirm": (
            "Repornesc serviciul `{service}` (oprire controlată + auto-restart systemd)?"
        ),
    },
}


def t(lang: str, key: str, **kwargs: object) -> str:
    """Return a localized UI string formatted with kwargs, falling back to English."""
    catalog = STRINGS.get(lang, STRINGS["en"])
    template = catalog.get(key) or STRINGS["en"][key]
    return template.format(**kwargs) if kwargs else template


def weekday_name(lang: str, weekday_idx: int) -> str:
    """Return localized weekday name for datetime.weekday() (0=Monday)."""
    table = WEEKDAYS.get(lang, WEEKDAYS["en"])
    return table.get(weekday_idx, "")

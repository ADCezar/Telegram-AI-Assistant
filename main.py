"""Telegram personal assistant entrypoint (polling + JobQueue + Gemini Interactions API)."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
from datetime import datetime, time, timezone

import httpx
from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    Defaults,
    MessageHandler,
    filters,
)

from config import (
    MODEL_CATALOG,
    Settings,
    extract_model_override,
    load_settings,
    resolve_model_alias,
    sanitize_error,
)
from core.agent import AgentRunner
from core.auth import is_authorized
from core.confirmations import ConfirmationManager
from core.db import Database
from core.i18n import t
from core.media import MediaTooLargeError, TurnMediaContext, extract_telegram_media
from core.registry import ToolContext, ToolRegistry
from core.telegram_utils import send_safe_message, typing_loop
from tools import register_all_tools
from tools.google_workspace import is_google_workspace_configured
from tools.reminders import build_morning_digest_text, rehydrate_reminders
from tools.vm_monitor import read_vm_metrics

logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


def _schedule_graceful_exit(app: Application) -> None:
    """Trigger a clean process exit after response flush so systemd restarts the bot."""
    loop = asyncio.get_running_loop()

    def _terminate() -> None:
        logger.info("Graceful self-restart requested; terminating process.")
        if os.name == "posix":
            os.kill(os.getpid(), signal.SIGTERM)
        else:
            app.stop_running()

    loop.call_later(1.5, _terminate)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.application.bot_data["settings"]
    if not is_authorized(update, settings.allowed_user_id):
        return
    assert update.message is not None
    await send_safe_message(
        update.message,
        t(
            settings.bot_language,
            "start_msg",
            quick_tasks=settings.obsidian_quick_tasks_path,
            digest_time=f"{settings.digest_hour:02d}:{settings.digest_minute:02d}",
            timezone=settings.timezone_name,
        ),
    )


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.application.bot_data["settings"]
    if not is_authorized(update, settings.allowed_user_id):
        return
    assert update.message is not None
    await send_safe_message(
        update.message,
        t(
            settings.bot_language,
            "help_msg",
            quick_tasks=settings.obsidian_quick_tasks_path,
        ),
    )


async def cmd_task(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.application.bot_data["settings"]
    if not is_authorized(update, settings.allowed_user_id):
        return
    assert update.message is not None and update.effective_chat is not None
    lang = settings.bot_language

    task_text = " ".join(context.args).strip()
    if not task_text:
        await send_safe_message(update.message, t(lang, "task_usage"))
        return

    registry: ToolRegistry = context.application.bot_data["registry"]
    spec = registry.get("manage_quick_tasks")
    if spec is None:
        await update.message.reply_text(t(lang, "task_tool_unavailable"))
        return

    tool_ctx = ToolContext(
        chat_id=update.effective_chat.id,
        db=context.application.bot_data["db"],
        settings=settings,
        http_client=context.application.bot_data["http_client"],
        media=TurnMediaContext(),
        job_queue=context.job_queue,
    )
    try:
        res = await spec.handler({"action": "add", "task_text": task_text}, tool_ctx)
        if res.get("ok"):
            await send_safe_message(
                update.message,
                t(
                    lang,
                    "task_added",
                    quick_tasks=settings.obsidian_quick_tasks_path,
                    task_text=task_text,
                ),
            )
        else:
            await update.message.reply_text(
                t(lang, "task_add_failed", error=res.get("error", "unknown error"))
            )
    except Exception as exc:
        logger.exception("Quick task command failed")
        safe = sanitize_error(exc, settings.secret_values)
        await update.message.reply_text(t(lang, "task_save_error", error=safe))


def _build_model_keyboard(active_model: str, lang: str = "en") -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    current_row: list[InlineKeyboardButton] = []
    for alias, (model_id, label, _) in MODEL_CATALOG.items():
        prefix = "✓ " if model_id == active_model else ""
        current_row.append(
            InlineKeyboardButton(f"{prefix}{label}", callback_data=f"model:{alias}")
        )
        if len(current_row) == 2:
            rows.append(current_row)
            current_row = []
    if current_row:
        rows.append(current_row)
    rows.append(
        [InlineKeyboardButton(t(lang, "model_reset_btn"), callback_data="model:default")]
    )
    return InlineKeyboardMarkup(rows)


async def cmd_model(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.application.bot_data["settings"]
    if not is_authorized(update, settings.allowed_user_id):
        return
    assert update.message is not None and update.effective_chat is not None
    db: Database = context.application.bot_data["db"]
    chat_id = update.effective_chat.id
    lang = settings.bot_language

    if context.args:
        arg = " ".join(context.args).strip().lower()
        if arg in {"default", "reset", "implicit"}:
            await db.set_preferred_model(chat_id, None)
            await send_safe_message(
                update.message,
                t(lang, "model_reset_ok", model=settings.gemini_model),
            )
            return

        resolved = resolve_model_alias(arg)
        if resolved is None:
            aliases = ", ".join(f"`{k}`" for k in MODEL_CATALOG)
            await send_safe_message(
                update.message,
                t(lang, "model_unknown", arg=arg, aliases=aliases),
            )
            return

        await db.set_preferred_model(chat_id, resolved)
        await send_safe_message(
            update.message,
            t(lang, "model_set_ok", model=resolved),
        )
        return

    preferred = await db.get_preferred_model(chat_id)
    active_model = preferred or settings.gemini_model
    source_note = (
        t(lang, "model_source_manual") if preferred else t(lang, "model_source_default")
    )
    fallback_str = (
        ", ".join(f"`{m}`" for m in settings.gemini_fallback_models)
        or t(lang, "model_none")
    )

    menu_text = t(
        lang,
        "model_menu",
        active_model=active_model,
        source_note=source_note,
        fallback_str=fallback_str,
    )
    await send_safe_message(
        update.message,
        menu_text,
        reply_markup=_build_model_keyboard(active_model, lang=lang),
    )


async def handle_model_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    settings: Settings = context.application.bot_data["settings"]
    if not is_authorized(update, settings.allowed_user_id):
        return

    query = update.callback_query
    chat = update.effective_chat
    if query is None or chat is None or not query.data:
        return

    await query.answer()
    _, _, selection = query.data.partition(":")
    db: Database = context.application.bot_data["db"]
    lang = settings.bot_language

    if selection == "default":
        await db.set_preferred_model(chat.id, None)
        text = t(lang, "model_reset_ok", model=settings.gemini_model)
    else:
        resolved = resolve_model_alias(selection)
        if resolved is None:
            await query.edit_message_text(t(lang, "model_invalid_selection"))
            return
        await db.set_preferred_model(chat.id, resolved)
        text = t(lang, "model_switched", model=resolved)

    await send_safe_message(query, text, edit=True)


def _format_usage_lines(label: str, rows: list[dict], lang: str = "en") -> str:
    if not rows:
        return t(lang, "usage_zero", label=label)
    total = sum(int(r["total_tokens"]) for r in rows)
    parts = [
        f"`{r['model']}`: {r['prompt_tokens']:,} in / {r['output_tokens']:,} out "
        f"({r['cached_tokens']:,} cached)"
        for r in rows
    ]
    return t(
        lang,
        "usage_summary",
        label=label,
        total=f"{total:,}",
        parts="\n  ".join(parts),
    )


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.application.bot_data["settings"]
    if not is_authorized(update, settings.allowed_user_id):
        return
    assert update.message is not None and update.effective_chat is not None
    db: Database = context.application.bot_data["db"]
    lang = settings.bot_language

    preferred = await db.get_preferred_model(update.effective_chat.id)
    active_model = preferred or settings.gemini_model
    model_note = t(lang, "status_manual") if preferred else t(lang, "status_default")
    fallback_line = ", ".join(settings.gemini_fallback_models) or "none"

    now_local = datetime.now(settings.tz)
    today_since = (
        datetime.combine(now_local.date(), time(0, 0, 0), tzinfo=settings.tz)
        .astimezone(timezone.utc)
        .isoformat()
    )
    month_since = (
        datetime.combine(now_local.date().replace(day=1), time(0, 0, 0), tzinfo=settings.tz)
        .astimezone(timezone.utc)
        .isoformat()
    )
    today_usage = await db.get_usage_summary(today_since)
    month_usage = await db.get_usage_summary(month_since)
    facts_count = len(await db.list_facts())

    metrics = read_vm_metrics()
    ram_line = (
        f"{metrics['ram_used_mib']}/{metrics['ram_total_mib']} MiB ({metrics['ram_used_percent']}%)"
        if "ram_total_mib" in metrics
        else "n/a"
    )
    swap_line = (
        f"{metrics['swap_used_mib']}/{metrics['swap_total_mib']} MiB"
        if "swap_total_mib" in metrics
        else "n/a"
    )
    gws_status = (
        t(lang, "gws_connected")
        if is_google_workspace_configured(settings)
        else t(lang, "gws_unconfigured")
    )
    await send_safe_message(
        update.message,
        t(
            lang,
            "status_msg",
            active_model=active_model,
            model_note=model_note,
            fallback_line=fallback_line,
            github_repo=settings.github_repo,
            github_branch=settings.github_branch,
            gws_status=gws_status,
            facts_count=facts_count,
            digest_time=f"{settings.digest_hour:02d}:{settings.digest_minute:02d}",
            timezone=settings.timezone_name,
            today_usage=_format_usage_lines(
                t(lang, "usage_today_label"), today_usage, lang=lang
            ),
            month_usage=_format_usage_lines(
                t(lang, "usage_month_label"), month_usage, lang=lang
            ),
            ram_line=ram_line,
            swap_line=swap_line,
            disk_free=metrics.get("disk_free_gib", "n/a"),
        ),
    )


async def cmd_digest(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.application.bot_data["settings"]
    if not is_authorized(update, settings.allowed_user_id):
        return
    assert update.message is not None and update.effective_chat is not None
    db: Database = context.application.bot_data["db"]
    http_client: httpx.AsyncClient = context.application.bot_data["http_client"]
    async with typing_loop(context.bot, update.effective_chat.id):
        text = await build_morning_digest_text(
            db=db, settings=settings, http_client=http_client
        )
    await send_safe_message(update.message, text)


async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.application.bot_data["settings"]
    if not is_authorized(update, settings.allowed_user_id):
        return
    assert update.message is not None and update.effective_chat is not None
    db: Database = context.application.bot_data["db"]
    await db.reset_session(update.effective_chat.id, clear_history=True)
    await update.message.reply_text(t(settings.bot_language, "reset_ok"))


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.application.bot_data["settings"]
    if not is_authorized(update, settings.allowed_user_id):
        return

    msg = update.message
    chat = update.effective_chat
    if msg is None or chat is None:
        return

    lang = settings.bot_language
    media_ctx = TurnMediaContext()
    try:
        async with typing_loop(context.bot, chat.id):
            try:
                media_ctx = await extract_telegram_media(msg, settings)
            except MediaTooLargeError as exc:
                await msg.reply_text(str(exc))
                return
            except Exception as exc:
                logger.exception("Media extraction error")
                safe = sanitize_error(exc, settings.secret_values)
                await msg.reply_text(t(lang, "media_download_error", error=safe))
                return

            user_text = msg.text or msg.caption or ""
            model_override, effective_text = extract_model_override(user_text)
            if not effective_text.strip() and not media_ctx.attachments:
                await msg.reply_text(t(lang, "unsupported_input"))
                return

            db: Database = context.application.bot_data["db"]
            http_client: httpx.AsyncClient = context.application.bot_data["http_client"]
            agent: AgentRunner = context.application.bot_data["agent"]

            tool_ctx = ToolContext(
                chat_id=chat.id,
                db=db,
                settings=settings,
                http_client=http_client,
                media=media_ctx,
                job_queue=context.job_queue,
                request_shutdown=lambda: _schedule_graceful_exit(context.application),
            )

            reply = await agent.run_turn(
                chat_id=chat.id,
                user_text=effective_text,
                media_ctx=media_ctx,
                tool_ctx=tool_ctx,
                model_override=model_override,
            )

        display_text = reply.text
        notes: list[str] = []
        if reply.fallback_from:
            notes.append(f"_(fallback: {reply.model_used})_")
        if reply.usage_warning:
            notes.append(reply.usage_warning)
        if notes:
            display_text = f"{display_text}\n\n" + "\n".join(notes)

        await send_safe_message(msg, display_text)

        for summary, keyboard in reply.pending_confirmations:
            await send_safe_message(
                msg,
                t(lang, "confirm_required_header", summary=summary),
                reply_markup=keyboard,
            )
    except Exception as exc:
        logger.exception("Agent turn failed")
        safe = sanitize_error(exc, settings.secret_values)
        await msg.reply_text(t(lang, "turn_failed", error=safe))
    finally:
        media_ctx.clear()


async def handle_confirmation_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    settings: Settings = context.application.bot_data["settings"]
    if not is_authorized(update, settings.allowed_user_id):
        return

    query = update.callback_query
    chat = update.effective_chat
    if query is None or chat is None or not query.data:
        return

    await query.answer()
    action, _, token = query.data.partition(":")

    db: Database = context.application.bot_data["db"]
    http_client: httpx.AsyncClient = context.application.bot_data["http_client"]
    registry: ToolRegistry = context.application.bot_data["registry"]
    confirmations: ConfirmationManager = context.application.bot_data["confirmations"]

    tool_ctx = ToolContext(
        chat_id=chat.id,
        db=db,
        settings=settings,
        http_client=http_client,
        media=TurnMediaContext(),
        job_queue=context.job_queue,
        request_shutdown=lambda: _schedule_graceful_exit(context.application),
    )

    _, status_text = await confirmations.process_callback(
        action=action,
        token=token,
        chat_id=chat.id,
        registry=registry,
        tool_ctx=tool_ctx,
    )
    await send_safe_message(query, status_text, edit=True)


def build_application(settings: Settings) -> Application:
    """Wire Application, dependencies, lifecycle hooks, and Telegram handlers."""
    db = Database(settings.db_path)
    registry = ToolRegistry()
    register_all_tools(registry, settings=settings)
    confirmations = ConfirmationManager(db=db, settings=settings)
    agent = AgentRunner(
        settings=settings,
        db=db,
        registry=registry,
        confirmations=confirmations,
    )
    lang = settings.bot_language

    async def on_post_init(app: Application) -> None:
        await db.connect()
        http_client = httpx.AsyncClient(timeout=20.0)
        app.bot_data["settings"] = settings
        app.bot_data["db"] = db
        app.bot_data["http_client"] = http_client
        app.bot_data["registry"] = registry
        app.bot_data["confirmations"] = confirmations
        app.bot_data["agent"] = agent
        await rehydrate_reminders(app, db, settings)
        try:
            await app.bot.set_my_commands(
                [
                    BotCommand("help", t(lang, "cmd_desc_help")),
                    BotCommand("status", t(lang, "cmd_desc_status")),
                    BotCommand("model", t(lang, "cmd_desc_model")),
                    BotCommand("digest", t(lang, "cmd_desc_digest")),
                    BotCommand("reset", t(lang, "cmd_desc_reset")),
                    BotCommand("t", t(lang, "cmd_desc_t")),
                ]
            )
        except Exception as exc:
            logger.warning(
                "Could not register Telegram menu commands: %s",
                sanitize_error(exc, settings.secret_values),
            )

    async def on_post_shutdown(app: Application) -> None:
        http_client: httpx.AsyncClient | None = app.bot_data.get("http_client")
        if http_client is not None:
            await http_client.aclose()
        await db.close()

    app = (
        Application.builder()
        .token(settings.telegram_bot_token)
        .defaults(Defaults(tzinfo=settings.tz))
        .post_init(on_post_init)
        .post_shutdown(on_post_shutdown)
        .build()
    )

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("model", cmd_model))
    app.add_handler(CommandHandler("digest", cmd_digest))
    app.add_handler(CommandHandler("t", cmd_task))
    app.add_handler(CommandHandler("reset", cmd_reset))
    app.add_handler(
        CallbackQueryHandler(
            handle_model_callback,
            pattern=r"^model:[a-z0-9._-]+$",
        )
    )
    app.add_handler(
        CallbackQueryHandler(
            handle_confirmation_callback,
            pattern=r"^(confirm|cancel):[A-Za-z0-9_-]+$",
        )
    )
    app.add_handler(
        MessageHandler(
            (
                filters.TEXT
                | filters.VOICE
                | filters.AUDIO
                | filters.PHOTO
                | filters.Document.PDF
            )
            & ~filters.COMMAND,
            handle_message,
        )
    )
    return app


def main() -> None:
    settings = load_settings()
    app = build_application(settings)
    logger.info("Telegram-AI-Assistant starting (polling)...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()

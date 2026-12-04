"""Tier 2 confirmation workflow backed by Telegram InlineKeyboard and SQLite."""

from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from config import Settings, sanitize_error
from core.db import Database
from core.i18n import t
from core.registry import ToolContext, ToolRegistry, ToolSpec

logger = logging.getLogger(__name__)


class ConfirmationManager:
    """Creates and processes single-use confirmations for high-impact tool calls."""

    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    async def create_confirmation(
        self,
        chat_id: int,
        spec: ToolSpec,
        arguments: dict[str, Any],
    ) -> tuple[str, InlineKeyboardMarkup, str]:
        """Persist a pending action and return (token, keyboard, summary_text)."""
        lang = self.settings.bot_language
        token = secrets.token_urlsafe(12)
        summary = (
            spec.describe_confirmation(arguments)
            if spec.describe_confirmation is not None
            else t(lang, "confirm_default_summary", tool_name=spec.name)
        )
        expires_at = (
            datetime.now(timezone.utc)
            + timedelta(seconds=self.settings.confirmation_ttl_seconds)
        ).isoformat()

        await self.db.create_pending_action(
            token=token,
            chat_id=chat_id,
            tool_name=spec.name,
            arguments=arguments,
            summary=summary,
            expires_at=expires_at,
        )

        keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(t(lang, "confirm_btn"), callback_data=f"confirm:{token}"),
                    InlineKeyboardButton(t(lang, "cancel_btn"), callback_data=f"cancel:{token}"),
                ]
            ]
        )
        return token, keyboard, summary

    async def process_callback(
        self,
        action: str,
        token: str,
        chat_id: int,
        registry: ToolRegistry,
        tool_ctx: ToolContext,
    ) -> tuple[bool, str]:
        """Handle a user click on a Confirm/Cancel button."""
        lang = self.settings.bot_language
        if action == "cancel":
            cancelled = await self.db.cancel_pending_action(token=token, chat_id=chat_id)
            if cancelled:
                return True, t(lang, "confirm_cancelled")
            return False, t(lang, "confirm_expired_or_done")

        if action != "confirm":
            return False, t(lang, "confirm_unknown")

        status, record = await self.db.consume_pending_action(token=token, chat_id=chat_id)
        if status == "not_found":
            return False, t(lang, "confirm_not_found")
        if status == "already_used":
            return False, t(lang, "confirm_already_used")
        if status == "expired" or record is None:
            return False, t(lang, "confirm_expired")

        spec = registry.get(record.tool_name)
        if spec is None:
            return False, t(lang, "confirm_tool_missing", tool_name=record.tool_name)

        try:
            result = await spec.handler(record.arguments, tool_ctx)
        except Exception as exc:
            logger.exception("Confirmed tool '%s' failed", record.tool_name)
            safe = sanitize_error(exc, self.settings.secret_values)
            return False, t(lang, "confirm_exec_error", tool_name=record.tool_name, error=safe)

        if isinstance(result, dict) and result.get("ok") is False:
            msg = (
                result.get("error")
                or result.get("message")
                or t(lang, "confirm_rejected_default")
            )
            return False, f"❌ {msg}"

        detail = ""
        if isinstance(result, dict):
            detail = str(result.get("message") or result.get("summary") or "")
        base = t(lang, "confirm_executed", summary=record.summary)
        return True, base + (f"\n{detail}" if detail else "")

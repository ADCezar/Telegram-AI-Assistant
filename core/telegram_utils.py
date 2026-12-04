"""Resilient Telegram messaging helpers (typing loop, chunking, Markdown fallback)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from telegram.constants import ChatAction
from telegram.error import BadRequest

logger = logging.getLogger(__name__)


def split_telegram_message(text: str, limit: int = 4000) -> list[str]:
    """Split long replies cleanly on paragraph/line boundaries within Telegram limits."""
    cleaned = text.strip()
    if not cleaned:
        return ["Done."]
    if len(cleaned) <= limit:
        return [cleaned]

    chunks: list[str] = []
    remaining = cleaned
    while remaining:
        if len(remaining) <= limit:
            chunks.append(remaining)
            break

        split_at = remaining.rfind("\n\n", 0, limit)
        if split_at <= 0:
            split_at = remaining.rfind("\n", 0, limit)
        if split_at <= 0:
            split_at = remaining.rfind(" ", 0, limit)
        if split_at <= 0:
            split_at = limit

        chunk = remaining[:split_at].rstrip()
        if chunk:
            chunks.append(chunk)
        remaining = remaining[split_at:].lstrip()

    return chunks or ["Done."]


async def send_safe_message(
    target: Any,
    text: str,
    reply_markup: Any = None,
    *,
    chat_id: int | None = None,
    edit: bool = False,
) -> None:
    """Send or edit Telegram text safely with >4000 chunking and Markdown fallback."""
    chunks = split_telegram_message(text, limit=4000)

    if edit:
        first = chunks[0]
        edit_kwargs: dict[str, Any] = {}
        if reply_markup is not None:
            edit_kwargs["reply_markup"] = reply_markup
        try:
            await target.edit_message_text(first, parse_mode="Markdown", **edit_kwargs)
        except BadRequest:
            await target.edit_message_text(first, **edit_kwargs)
        return

    for idx, chunk in enumerate(chunks):
        markup = reply_markup if idx == len(chunks) - 1 else None
        extra_kwargs: dict[str, Any] = {}
        if markup is not None:
            extra_kwargs["reply_markup"] = markup
        if chat_id is not None:
            try:
                await target.send_message(
                    chat_id=chat_id,
                    text=chunk,
                    parse_mode="Markdown",
                    **extra_kwargs,
                )
            except BadRequest:
                await target.send_message(
                    chat_id=chat_id,
                    text=chunk,
                    **extra_kwargs,
                )
        else:
            try:
                await target.reply_text(
                    chunk,
                    parse_mode="Markdown",
                    **extra_kwargs,
                )
            except BadRequest:
                await target.reply_text(
                    chunk,
                    **extra_kwargs,
                )


@asynccontextmanager
async def typing_loop(
    bot: Any, chat_id: int, interval: float = 4.0
) -> AsyncIterator[None]:
    """Continuously emit ChatAction.TYPING while long tool/model operations run."""
    stop_event = asyncio.Event()

    async def _worker() -> None:
        while not stop_event.is_set():
            try:
                await bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
            except Exception as exc:
                logger.debug("typing_loop suppressed error: %s", exc)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval)
            except asyncio.TimeoutError:
                continue

    task = asyncio.create_task(_worker())
    try:
        yield
    finally:
        stop_event.set()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

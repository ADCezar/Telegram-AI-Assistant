"""Gemini agent runtime with prefix caching, usage observability, fallback, and tool loop."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

import httpx
from google import genai
from google.genai import types
from telegram import InlineKeyboardMarkup

from config import Settings, sanitize_error
from core.confirmations import ConfirmationManager
from core.db import Database
from core.i18n import t
from core.media import TurnMediaContext
from core.prompts import build_dynamic_turn_context, build_system_instruction
from core.registry import RiskTier, ToolContext, ToolRegistry

logger = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})
NON_RETRYABLE_STATUS_CODES = frozenset({400, 401, 403, 404})
RETRYABLE_ERROR_MARKERS = (
    "503",
    "429",
    "service_unavailable",
    "unavailable",
    "resource_exhausted",
    "overloaded",
    "too many requests",
    "deadline_exceeded",
    "timed out",
    "timeout",
)


@dataclass(slots=True)
class AgentReply:
    """Final response from a single user turn."""

    text: str
    pending_confirmations: list[tuple[str, InlineKeyboardMarkup]] = field(default_factory=list)
    model_used: str = ""
    fallback_from: str | None = None
    usage_warning: str | None = None


def is_fallback_retryable_error(exc: Exception) -> bool:
    """Return True if an API/network exception warrants failing over to a fallback model."""
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError, httpx.TimeoutException)):
        return True

    status = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if isinstance(status, int):
        if status in NON_RETRYABLE_STATUS_CODES:
            return False
        if status in RETRYABLE_STATUS_CODES:
            return True

    msg = str(exc).lower()
    return any(marker in msg for marker in RETRYABLE_ERROR_MARKERS)


def _extract_output_text(interaction: Any) -> str:
    """Extract final text from an Interaction object."""
    text = getattr(interaction, "output_text", None)
    if isinstance(text, str) and text.strip():
        return text.strip()

    chunks: list[str] = []
    for step in getattr(interaction, "steps", None) or []:
        if getattr(step, "type", None) == "model_output":
            for item in getattr(step, "content", None) or []:
                if getattr(item, "type", None) == "text" and getattr(item, "text", None):
                    chunks.append(item.text)
    return "\n".join(chunks).strip()


def _extract_function_calls(interaction: Any) -> list[Any]:
    return [
        step
        for step in (getattr(interaction, "steps", None) or [])
        if getattr(step, "type", None) == "function_call"
    ]


def _extract_usage_counts(interaction: Any) -> tuple[int, int, int, int]:
    """Extract (prompt_tokens, output_tokens, cached_tokens, total_tokens) from Interaction."""
    usage = getattr(interaction, "usage", None) or getattr(interaction, "usage_metadata", None)
    if usage is None:
        return 0, 0, 0, 0

    def _get_int(*names: str) -> int:
        for name in names:
            val = usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)
            if isinstance(val, int):
                return val
        return 0

    prompt_t = _get_int("total_input_tokens", "prompt_token_count", "input_tokens")
    output_t = _get_int("total_output_tokens", "candidates_token_count", "output_tokens")
    cached_t = _get_int("total_cached_tokens", "cached_content_token_count", "cached_tokens")
    total_t = _get_int("total_tokens", "total_token_count") or (prompt_t + output_t)
    return prompt_t, output_t, cached_t, total_t


class AgentRunner:
    """Orchestrates Gemini Interactions API turns, short-term memory, and tool execution."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        registry: ToolRegistry,
        confirmations: ConfirmationManager,
        genai_client: genai.Client | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.registry = registry
        self.confirmations = confirmations
        self._warned_date: date | None = None
        self._system_instruction = build_system_instruction(settings)
        if genai_client is not None:
            self.client = genai_client
        else:
            http_options = types.HttpOptions(
                timeout=int(settings.gemini_timeout_seconds * 1000),
                retry_options=types.HttpRetryOptions(
                    attempts=settings.gemini_retry_attempts,
                    initial_delay=1.0,
                    max_delay=3.0,
                ),
            )
            self.client = genai.Client(
                api_key=settings.gemini_api_key,
                http_options=http_options,
            )

    def _build_model_chain(self, requested_model: str) -> list[str]:
        chain: list[str] = []
        for model_id in (
            requested_model,
            self.settings.gemini_model,
            *self.settings.gemini_fallback_models,
        ):
            if model_id and model_id not in chain:
                chain.append(model_id)
        return chain

    async def _resolve_session(
        self, chat_id: int, requested_model: str
    ) -> tuple[str | None, int, str]:
        """Return (previous_interaction_id, current_turn_count, fallback_context_text)."""
        session = await self.db.get_session(chat_id)
        now = datetime.now(timezone.utc)
        if session is None:
            return None, 0, ""

        try:
            last_dt = datetime.fromisoformat(session.last_activity_at)
            if last_dt.tzinfo is None:
                last_dt = last_dt.replace(tzinfo=timezone.utc)
        except ValueError:
            last_dt = now - timedelta(days=1)

        expired = (now - last_dt) > timedelta(minutes=self.settings.session_ttl_minutes)
        if expired:
            await self.db.reset_session(chat_id, clear_history=True)
            return None, 0, ""

        window_full = session.turn_count >= self.settings.max_memory_messages
        model_changed = bool(session.last_model and session.last_model != requested_model)
        if window_full or model_changed:
            history = await self.db.get_recent_messages(
                chat_id, limit=min(self.settings.max_memory_messages, 8)
            )
            return None, 0, self._format_history(history)

        return session.last_interaction_id, session.turn_count, ""

    @staticmethod
    def _format_history(messages: list[Any]) -> str:
        if not messages:
            return ""
        lines = ["<recent_conversation_context>"]
        for msg in messages:
            lines.append(f"{msg.role}: {msg.content}")
        lines.append("</recent_conversation_context>")
        return "\n".join(lines)

    async def _build_input_payload(
        self,
        user_text: str,
        media_ctx: TurnMediaContext,
        dynamic_context: str,
        fallback_context: str,
        extra_context: str = "",
    ) -> str | list[dict[str, Any]]:
        text_parts: list[str] = []
        if fallback_context:
            text_parts.append(fallback_context)
        if extra_context:
            text_parts.append(extra_context)
        if dynamic_context:
            text_parts.append(dynamic_context)

        media_desc = media_ctx.describe_for_prompt()
        if media_desc:
            text_parts.append(media_desc)

        cleaned_text = user_text.strip()
        if cleaned_text:
            text_parts.append(cleaned_text)
        elif media_ctx.attachments:
            text_parts.append(t(self.settings.bot_language, "media_fallback_prompt"))

        combined_text = "\n\n".join(text_parts)
        media_blocks = media_ctx.to_gemini_blocks()
        if not media_blocks:
            return combined_text

        blocks: list[dict[str, Any]] = [{"type": "text", "text": combined_text}]
        blocks.extend(media_blocks)
        return blocks

    async def _create_interaction(
        self,
        model: str,
        input_payload: Any,
        system_instruction: str,
        tools: list[dict[str, Any]],
        previous_interaction_id: str | None = None,
    ) -> Any:
        kwargs: dict[str, Any] = {
            "model": model,
            "input": input_payload,
            "system_instruction": system_instruction,
            "tools": tools,
            "generation_config": {"temperature": 0.2},
        }
        if previous_interaction_id:
            kwargs["previous_interaction_id"] = previous_interaction_id
        coro = self.client.aio.interactions.create(**kwargs)
        interaction = await asyncio.wait_for(coro, timeout=self.settings.gemini_timeout_seconds)

        prompt_t, output_t, cached_t, total_t = _extract_usage_counts(interaction)
        if total_t > 0 or prompt_t > 0 or output_t > 0:
            await self.db.log_usage(
                model=model,
                prompt_tokens=prompt_t,
                output_tokens=output_t,
                cached_tokens=cached_t,
                total_tokens=total_t,
            )
        return interaction

    async def _get_fresh_payload(
        self,
        chat_id: int,
        user_text: str,
        media_ctx: TurnMediaContext,
        dynamic_context: str,
        existing_fallback_ctx: str,
        extra_context: str = "",
    ) -> str | list[dict[str, Any]]:
        ctx = existing_fallback_ctx
        if not ctx:
            history = await self.db.get_recent_messages(
                chat_id, limit=min(self.settings.max_memory_messages, 8)
            )
            ctx = self._format_history(history)
        return await self._build_input_payload(
            user_text=user_text,
            media_ctx=media_ctx,
            dynamic_context=dynamic_context,
            fallback_context=ctx,
            extra_context=extra_context,
        )

    async def _run_initial_with_fallback(
        self,
        chat_id: int,
        model_chain: list[str],
        prev_id: str | None,
        turn_count: int,
        dynamic_context: str,
        fallback_ctx: str,
        user_text: str,
        media_ctx: TurnMediaContext,
        system_instruction: str,
        tools: list[dict[str, Any]],
    ) -> tuple[Any, str, int]:
        """Try primary then fallback models for the first hop of a turn."""
        primary_payload = await self._build_input_payload(
            user_text=user_text,
            media_ctx=media_ctx,
            dynamic_context=dynamic_context,
            fallback_context=fallback_ctx,
        )
        fresh_payload: Any | None = None
        last_exc: Exception | None = None

        for idx, candidate in enumerate(model_chain):
            use_prev = prev_id if (idx == 0 and prev_id) else None
            if use_prev is not None:
                payload = primary_payload
            else:
                if fresh_payload is None:
                    fresh_payload = await self._get_fresh_payload(
                        chat_id, user_text, media_ctx, dynamic_context, fallback_ctx
                    )
                payload = fresh_payload

            try:
                interaction = await self._create_interaction(
                    model=candidate,
                    input_payload=payload,
                    system_instruction=system_instruction,
                    tools=tools,
                    previous_interaction_id=use_prev,
                )
                return interaction, candidate, (turn_count if use_prev else 0)
            except Exception as exc:
                last_exc = exc
                if use_prev is not None and not is_fallback_retryable_error(exc):
                    logger.warning(
                        "previous_interaction_id=%s failed (%s); retrying %s with SQLite history.",
                        use_prev,
                        sanitize_error(exc, self.settings.secret_values),
                        candidate,
                    )
                    if fresh_payload is None:
                        fresh_payload = await self._get_fresh_payload(
                            chat_id, user_text, media_ctx, dynamic_context, fallback_ctx
                        )
                    try:
                        interaction = await self._create_interaction(
                            model=candidate,
                            input_payload=fresh_payload,
                            system_instruction=system_instruction,
                            tools=tools,
                            previous_interaction_id=None,
                        )
                        return interaction, candidate, 0
                    except Exception as inner_exc:
                        last_exc = inner_exc
                        exc = inner_exc

                if is_fallback_retryable_error(exc) and idx + 1 < len(model_chain):
                    logger.warning(
                        "Model %s failed (%s); falling back to %s.",
                        candidate,
                        sanitize_error(exc, self.settings.secret_values),
                        model_chain[idx + 1],
                    )
                    continue
                raise

        assert last_exc is not None
        raise last_exc

    async def _continue_tool_hop_with_fallback(
        self,
        chat_id: int,
        active_model: str,
        model_chain: list[str],
        interaction_id: str,
        tool_results: list[dict[str, Any]],
        executed_trace: list[dict[str, Any]],
        dynamic_context: str,
        fallback_ctx: str,
        user_text: str,
        media_ctx: TurnMediaContext,
        system_instruction: str,
        tools: list[dict[str, Any]],
    ) -> tuple[Any, str]:
        """Send function_result back, failing over cleanly if the active model errors."""
        start_idx = model_chain.index(active_model) if active_model in model_chain else 0
        candidates = model_chain[start_idx:]
        last_exc: Exception | None = None

        for idx, candidate in enumerate(candidates):
            if idx == 0:
                try:
                    interaction = await self._create_interaction(
                        model=candidate,
                        input_payload=tool_results,
                        system_instruction=system_instruction,
                        tools=tools,
                        previous_interaction_id=interaction_id,
                    )
                    return interaction, candidate
                except Exception as exc:
                    last_exc = exc
                    if is_fallback_retryable_error(exc) and len(candidates) > 1:
                        logger.warning(
                            "Tool-hop on %s failed (%s); falling back to %s.",
                            candidate,
                            sanitize_error(exc, self.settings.secret_values),
                            candidates[1],
                        )
                        continue
                    raise

            try:
                interaction = await self._create_interaction(
                    model=candidate,
                    input_payload=tool_results,
                    system_instruction=system_instruction,
                    tools=tools,
                    previous_interaction_id=interaction_id,
                )
                return interaction, candidate
            except Exception as chain_exc:
                if is_fallback_retryable_error(chain_exc):
                    last_exc = chain_exc
                    if idx + 1 < len(candidates):
                        logger.warning(
                            "Tool-hop on %s failed (%s); falling back to %s.",
                            candidate,
                            sanitize_error(chain_exc, self.settings.secret_values),
                            candidates[idx + 1],
                        )
                        continue
                    raise

                trace_block = (
                    "<tool_results_executed_this_turn>\n"
                    f"{json.dumps(executed_trace, ensure_ascii=False)}\n"
                    "</tool_results_executed_this_turn>"
                )
                fresh_payload = await self._get_fresh_payload(
                    chat_id,
                    user_text,
                    media_ctx,
                    dynamic_context,
                    fallback_ctx,
                    extra_context=trace_block,
                )
                try:
                    interaction = await self._create_interaction(
                        model=candidate,
                        input_payload=fresh_payload,
                        system_instruction=system_instruction,
                        tools=tools,
                        previous_interaction_id=None,
                    )
                    return interaction, candidate
                except Exception as fresh_exc:
                    last_exc = fresh_exc
                    if is_fallback_retryable_error(fresh_exc) and idx + 1 < len(candidates):
                        continue
                    raise

        assert last_exc is not None
        raise last_exc

    async def _check_daily_usage_warning(self) -> str | None:
        now_local = datetime.now(self.settings.tz)
        today_local = now_local.date()
        if self._warned_date == today_local:
            return None

        start_local = datetime.combine(today_local, time(0, 0, 0), tzinfo=self.settings.tz)
        since_utc = start_local.astimezone(timezone.utc).isoformat()
        today_total = await self.db.get_total_tokens_since(since_utc)
        if today_total >= self.settings.daily_token_warning_threshold:
            self._warned_date = today_local
            return t(
                self.settings.bot_language,
                "usage_warning",
                today_total=f"{today_total:,}",
                threshold=f"{self.settings.daily_token_warning_threshold:,}",
            )
        return None

    async def run_turn(
        self,
        chat_id: int,
        user_text: str,
        media_ctx: TurnMediaContext,
        tool_ctx: ToolContext,
        model_override: str | None = None,
    ) -> AgentReply:
        """Run one conversational turn including tool-calling hops and model fallback."""
        requested_model = (
            model_override
            or await self.db.get_preferred_model(chat_id)
            or self.settings.gemini_model
        )
        model_chain = self._build_model_chain(requested_model)
        system_instruction = self._system_instruction
        tools = self.registry.to_gemini_tools()
        facts = await self.db.list_facts()
        dynamic_context = build_dynamic_turn_context(self.settings, facts)
        prev_id, turn_count, fallback_ctx = await self._resolve_session(
            chat_id, requested_model
        )

        interaction, active_model, turn_count = await self._run_initial_with_fallback(
            chat_id=chat_id,
            model_chain=model_chain,
            prev_id=prev_id,
            turn_count=turn_count,
            dynamic_context=dynamic_context,
            fallback_ctx=fallback_ctx,
            user_text=user_text,
            media_ctx=media_ctx,
            system_instruction=system_instruction,
            tools=tools,
        )

        pending_confirmations: list[tuple[str, InlineKeyboardMarkup]] = []
        executed_trace: list[dict[str, Any]] = []

        for _hop in range(self.settings.max_tool_hops):
            calls = _extract_function_calls(interaction)
            if not calls:
                break

            tool_results: list[dict[str, Any]] = []
            for call in calls:
                call_id = call.id
                tool_name = call.name
                args = dict(getattr(call, "arguments", None) or {})
                spec = self.registry.get(tool_name)

                if spec is None:
                    err_obj = {"error": f"Unknown tool: {tool_name}"}
                    executed_trace.append({"tool": tool_name, "args": args, "result": err_obj})
                    tool_results.append(
                        {
                            "type": "function_result",
                            "call_id": call_id,
                            "name": tool_name,
                            "is_error": True,
                            "result": json.dumps(err_obj),
                        }
                    )
                    continue

                if spec.risk_tier == RiskTier.CONFIRMED:
                    _, keyboard, summary = await self.confirmations.create_confirmation(
                        chat_id=chat_id,
                        spec=spec,
                        arguments=args,
                    )
                    pending_confirmations.append((summary, keyboard))
                    res_obj = {"status": "confirmation_required", "summary": summary}
                    executed_trace.append({"tool": tool_name, "args": args, "result": res_obj})
                    tool_results.append(
                        {
                            "type": "function_result",
                            "call_id": call_id,
                            "name": tool_name,
                            "result": json.dumps(res_obj, ensure_ascii=False),
                        }
                    )
                    continue

                try:
                    result_obj = await spec.handler(args, tool_ctx)
                    executed_trace.append(
                        {"tool": tool_name, "args": args, "result": result_obj}
                    )
                    tool_results.append(
                        {
                            "type": "function_result",
                            "call_id": call_id,
                            "name": tool_name,
                            "result": json.dumps(result_obj, ensure_ascii=False),
                        }
                    )
                except Exception as exc:
                    logger.exception("Tool '%s' raised an exception", tool_name)
                    safe = sanitize_error(exc, self.settings.secret_values)
                    err_obj = {"error": safe}
                    executed_trace.append({"tool": tool_name, "args": args, "result": err_obj})
                    tool_results.append(
                        {
                            "type": "function_result",
                            "call_id": call_id,
                            "name": tool_name,
                            "is_error": True,
                            "result": json.dumps(err_obj, ensure_ascii=False),
                        }
                    )

            interaction, active_model = await self._continue_tool_hop_with_fallback(
                chat_id=chat_id,
                active_model=active_model,
                model_chain=model_chain,
                interaction_id=interaction.id,
                tool_results=tool_results,
                executed_trace=executed_trace,
                dynamic_context=dynamic_context,
                fallback_ctx=fallback_ctx,
                user_text=user_text,
                media_ctx=media_ctx,
                system_instruction=system_instruction,
                tools=tools,
            )

        extracted_text = _extract_output_text(interaction)
        if extracted_text:
            reply_text = extracted_text
        elif pending_confirmations:
            reply_text = t(self.settings.bot_language, "confirm_pending_fallback")
        else:
            reply_text = t(self.settings.bot_language, "done_fallback")

        # Store strictly user text and final reply (never raw tool payloads)
        user_summary = user_text.strip() or (
            "[Attachment: "
            + ", ".join(a.filename for a in media_ctx.attachments.values())
            + "]"
        )
        await self.db.add_message(
            chat_id, "user", user_summary, max_messages=self.settings.max_memory_messages
        )
        await self.db.add_message(
            chat_id, "assistant", reply_text, max_messages=self.settings.max_memory_messages
        )
        await self.db.update_session(
            chat_id=chat_id,
            last_interaction_id=getattr(interaction, "id", None),
            turn_count=turn_count + 2,
            last_model=active_model,
        )

        usage_warning = await self._check_daily_usage_warning()
        fallback_from = requested_model if active_model != requested_model else None
        return AgentReply(
            text=reply_text,
            pending_confirmations=pending_confirmations,
            model_used=active_model,
            fallback_from=fallback_from,
            usage_warning=usage_warning,
        )

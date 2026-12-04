"""Gmail v1 tools (read, search, and Draft creation only — zero auto-send)."""

from __future__ import annotations

import base64
import re
from email.message import EmailMessage
from typing import Any

from bs4 import BeautifulSoup

from config import MAX_TOOL_TEXT_CHARS
from core.registry import RiskTier, ToolContext, ToolRegistry, ToolSpec
from tools.google.auth import GoogleAuthError, ServiceFactory, auth_error_result, run_google_call


def decode_b64url(data: str) -> str:
    padded = data + ("=" * (-len(data) % 4))
    raw_bytes = base64.urlsafe_b64decode(padded.encode("ascii"))
    return raw_bytes.decode("utf-8", errors="replace")


def extract_gmail_body(payload: dict[str, Any]) -> str:
    """Recursively extract clean plain text (or stripped HTML) from a Gmail payload."""
    plain_parts: list[str] = []
    html_parts: list[str] = []

    def _walk(node: dict[str, Any]) -> None:
        mime = str(node.get("mimeType", "")).lower()
        body_data = (node.get("body") or {}).get("data")
        if body_data and mime == "text/plain":
            plain_parts.append(decode_b64url(body_data))
        elif body_data and mime == "text/html":
            html_parts.append(decode_b64url(body_data))
        for child in node.get("parts") or []:
            _walk(child)

    _walk(payload)
    if plain_parts:
        text = "\n".join(plain_parts)
    elif html_parts:
        soup = BeautifulSoup("\n".join(html_parts), "html.parser")
        for tag in soup(["script", "style"]):
            tag.decompose()
        text = soup.get_text(" ")
    else:
        return ""

    return re.sub(r"[ \t]+", " ", re.sub(r"\n{3,}", "\n\n", text)).strip()


def headers_map(headers: list[dict[str, str]]) -> dict[str, str]:
    return {str(h.get("name", "")).lower(): str(h.get("value", "")) for h in headers}


def _sanitize_header_value(value: str) -> str:
    """Strip CR/LF characters to prevent MIME header injection."""
    return re.sub(r"[\r\n]+", " ", value).strip()


def build_draft_raw(to: str, subject: str, body: str) -> str:
    msg = EmailMessage()
    msg["To"] = _sanitize_header_value(to)
    msg["Subject"] = _sanitize_header_value(subject)
    msg.set_content(body, charset="utf-8")
    return base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")


def register_gmail_tools(
    registry: ToolRegistry,
    service_factory: ServiceFactory | None = None,
) -> None:
    async def handle_search_gmail(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        query = str(args.get("query", "")).strip() or "in:inbox"
        max_results = min(10, max(1, int(args.get("max_results", 5))))

        def _search(svc: Any) -> list[dict[str, Any]]:
            listed = (
                svc.users()
                .messages()
                .list(userId="me", q=query, maxResults=max_results)
                .execute()
            )
            out: list[dict[str, Any]] = []
            for meta in listed.get("messages", [])[:max_results]:
                detail = (
                    svc.users()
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
                out.append(
                    {
                        "id": detail.get("id", meta["id"]),
                        "from": hdrs.get("from", ""),
                        "subject": hdrs.get("subject", "(no subject)"),
                        "date": hdrs.get("date", ""),
                        "snippet": detail.get("snippet", ""),
                    }
                )
            return out

        try:
            messages = await run_google_call(
                ctx.settings, "gmail", "v1", _search, service_factory=service_factory
            )
        except GoogleAuthError as exc:
            return auth_error_result(exc)
        return {"ok": True, "query": query, "messages": messages}

    async def handle_read_gmail_message(
        args: dict[str, Any], ctx: ToolContext
    ) -> dict[str, Any]:
        message_id = str(args.get("message_id", "")).strip()
        if not message_id:
            return {"ok": False, "error": "message_id is required."}

        try:
            detail = await run_google_call(
                ctx.settings,
                "gmail",
                "v1",
                lambda svc: (
                    svc.users().messages().get(userId="me", id=message_id, format="full").execute()
                ),
                service_factory=service_factory,
            )
        except GoogleAuthError as exc:
            return auth_error_result(exc)

        payload = detail.get("payload", {})
        hdrs = headers_map(payload.get("headers", []))
        body = extract_gmail_body(payload) or detail.get("snippet", "")
        truncated = len(body) > MAX_TOOL_TEXT_CHARS
        return {
            "ok": True,
            "id": detail.get("id", message_id),
            "from": hdrs.get("from", ""),
            "to": hdrs.get("to", ""),
            "subject": hdrs.get("subject", "(no subject)"),
            "date": hdrs.get("date", ""),
            "body": body[:MAX_TOOL_TEXT_CHARS],
            "truncated": truncated,
        }

    async def handle_create_gmail_draft(
        args: dict[str, Any], ctx: ToolContext
    ) -> dict[str, Any]:
        to = _sanitize_header_value(str(args.get("to", "")))
        subject = _sanitize_header_value(str(args.get("subject", "")))
        body = str(args.get("body", "")).strip()
        if not to or not subject or not body:
            return {"ok": False, "error": "to, subject, and body are required."}

        raw = build_draft_raw(to=to, subject=subject, body=body)
        try:
            draft = await run_google_call(
                ctx.settings,
                "gmail",
                "v1",
                lambda svc: (
                    svc.users()
                    .drafts()
                    .create(userId="me", body={"message": {"raw": raw}})
                    .execute()
                ),
                service_factory=service_factory,
            )
        except GoogleAuthError as exc:
            return auth_error_result(exc)

        return {
            "ok": True,
            "draft_id": draft.get("id", ""),
            "to": to,
            "subject": subject,
            "note": "Draft created in Gmail (not sent).",
        }

    registry.register(
        ToolSpec(
            name="search_gmail",
            description="Search Gmail messages by query (returns metadata + snippet).",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Gmail search query."},
                    "max_results": {"type": "integer", "description": "1..10 (default 5)."},
                },
                "required": ["query"],
            },
            risk_tier=RiskTier.READ,
            handler=handle_search_gmail,
        )
    )

    registry.register(
        ToolSpec(
            name="read_gmail_message",
            description="Read cleaned email body and headers by message_id.",
            parameters={
                "type": "object",
                "properties": {"message_id": {"type": "string", "description": "Message ID."}},
                "required": ["message_id"],
            },
            risk_tier=RiskTier.READ,
            handler=handle_read_gmail_message,
        )
    )

    registry.register(
        ToolSpec(
            name="create_gmail_draft",
            description="Create a Gmail Draft without sending.",
            parameters={
                "type": "object",
                "properties": {
                    "to": {"type": "string", "description": "Recipient email."},
                    "subject": {"type": "string", "description": "Subject."},
                    "body": {"type": "string", "description": "Plain-text body."},
                },
                "required": ["to", "subject", "body"],
            },
            risk_tier=RiskTier.SAFE_WRITE,
            handler=handle_create_gmail_draft,
        )
    )

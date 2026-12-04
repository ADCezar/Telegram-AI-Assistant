"""Google Contacts (People v1), Drive v3, and Sheets v4 tools."""

from __future__ import annotations

import io
import json
from typing import Any

from googleapiclient.http import MediaIoBaseDownload
from pypdf import PdfReader

from config import MAX_DRIVE_BINARY_BYTES, MAX_TOOL_TEXT_CHARS
from core.i18n import t
from core.registry import RiskTier, ToolContext, ToolRegistry, ToolSpec
from tools.google.auth import GoogleAuthError, ServiceFactory, auth_error_result, run_google_call

SUPPORTED_EXPORT_MIMES: dict[str, str] = {
    "application/vnd.google-apps.document": "text/plain",
    "application/vnd.google-apps.spreadsheet": "text/csv",
    "application/vnd.google-apps.presentation": "text/plain",
}


class FileTooLargeError(ValueError):
    """Raised when a Drive file exceeds MAX_DRIVE_BINARY_BYTES."""


def _download_request_bytes(
    request: Any, max_bytes: int, too_large_msg: str = "File exceeds the 5 MB download limit."
) -> bytes:
    """Download a Google Drive media/export request with strict byte-size enforcement."""
    if isinstance(request, (bytes, bytearray)):
        if len(request) > max_bytes:
            raise FileTooLargeError(too_large_msg)
        return bytes(request)

    if getattr(request, "http", None) is not None:
        buf = io.BytesIO()
        downloader = MediaIoBaseDownload(buf, request, chunksize=512 * 1024)
        done = False
        while not done:
            _, done = downloader.next_chunk()
            if buf.tell() > max_bytes:
                raise FileTooLargeError(too_large_msg)
        return buf.getvalue()

    raw = request.execute()
    if isinstance(raw, str):
        raw_bytes = raw.encode("utf-8")
    elif isinstance(raw, (bytes, bytearray)):
        raw_bytes = bytes(raw)
    else:
        raw_bytes = json.dumps(raw, ensure_ascii=False).encode("utf-8")
    if len(raw_bytes) > max_bytes:
        raise FileTooLargeError(too_large_msg)
    return raw_bytes


def _extract_pdf_text(raw_bytes: bytes, max_chars: int) -> tuple[str, bool]:
    reader = PdfReader(io.BytesIO(raw_bytes))
    chunks: list[str] = []
    total_len = 0
    for page in reader.pages:
        page_text = (page.extract_text() or "").strip()
        if page_text:
            chunks.append(page_text)
            total_len += len(page_text) + 1
            if total_len > max_chars + 100:
                break
    combined = "\n".join(chunks).strip()
    return combined[:max_chars], len(combined) > max_chars


def _format_person(person: dict[str, Any]) -> dict[str, Any]:
    names = [n.get("displayName", "") for n in person.get("names", []) if n.get("displayName")]
    emails = [e.get("value", "") for e in person.get("emailAddresses", []) if e.get("value")]
    phones = [p.get("value", "") for p in person.get("phoneNumbers", []) if p.get("value")]
    return {
        "name": names[0] if names else "(No name)",
        "emails": emails,
        "phones": phones,
    }


def _is_readable_mime(mime: str) -> bool:
    if mime in SUPPORTED_EXPORT_MIMES:
        return True
    if mime == "application/pdf" or mime.startswith("text/"):
        return True
    return mime in {"application/json", "application/xml"}


def register_drive_sheets_contacts_tools(
    registry: ToolRegistry,
    service_factory: ServiceFactory | None = None,
) -> None:
    async def handle_search_contacts(
        args: dict[str, Any], ctx: ToolContext
    ) -> dict[str, Any]:
        query = str(args.get("query", "")).strip()
        if not query:
            return {"ok": False, "error": "query is required."}
        max_results = min(10, max(1, int(args.get("max_results", 5))))

        def _search(svc: Any) -> list[dict[str, Any]]:
            resp = (
                svc.people()
                .searchContacts(
                    query=query,
                    readMask="names,emailAddresses,phoneNumbers",
                    pageSize=max_results,
                )
                .execute()
            )
            results = [_format_person(r.get("person", {})) for r in resp.get("results", [])]
            if results:
                return results[:max_results]

            # Fallback substring scan on connections for partial matches
            conn_resp = (
                svc.people()
                .connections()
                .list(
                    resourceName="people/me",
                    personFields="names,emailAddresses,phoneNumbers",
                    pageSize=100,
                )
                .execute()
            )
            q_low = query.lower()
            matched: list[dict[str, Any]] = []
            for person in conn_resp.get("connections", []):
                formatted = _format_person(person)
                haystack = " ".join(
                    [formatted["name"], *formatted["emails"], *formatted["phones"]]
                ).lower()
                if q_low in haystack:
                    matched.append(formatted)
                    if len(matched) >= max_results:
                        break
            return matched

        try:
            contacts = await run_google_call(
                ctx.settings, "people", "v1", _search, service_factory=service_factory
            )
        except GoogleAuthError as exc:
            return auth_error_result(exc)
        return {"ok": True, "query": query, "contacts": contacts}

    async def handle_search_drive_files(
        args: dict[str, Any], ctx: ToolContext
    ) -> dict[str, Any]:
        query = str(args.get("query", "")).strip()
        max_results = min(15, max(1, int(args.get("max_results", 8))))

        if query:
            escaped = query.replace("\\", "\\\\").replace("'", "\\'")
            drive_q = (
                f"trashed = false and (name contains '{escaped}' or fullText contains '{escaped}')"
            )
        else:
            drive_q = "trashed = false"

        try:
            files = await run_google_call(
                ctx.settings,
                "drive",
                "v3",
                lambda svc: (
                    svc.files()
                    .list(
                        q=drive_q,
                        pageSize=max_results,
                        orderBy="modifiedTime desc",
                        fields="files(id,name,mimeType,modifiedTime,webViewLink)",
                    )
                    .execute()
                    .get("files", [])
                ),
                service_factory=service_factory,
            )
        except GoogleAuthError as exc:
            return auth_error_result(exc)

        return {"ok": True, "query": query, "files": files}

    async def handle_read_drive_file(
        args: dict[str, Any], ctx: ToolContext
    ) -> dict[str, Any]:
        file_id = str(args.get("file_id", "")).strip()
        if not file_id:
            return {"ok": False, "error": "file_id is required."}

        lang = ctx.settings.bot_language
        too_large_msg = t(lang, "drive_too_large")

        def _read(svc: Any) -> dict[str, Any]:
            meta = (
                svc.files()
                .get(fileId=file_id, fields="id,name,mimeType,size")
                .execute()
            )
            mime = str(meta.get("mimeType", ""))
            name = str(meta.get("name", file_id))
            size_bytes = int(meta.get("size") or 0)

            if not _is_readable_mime(mime):
                return {
                    "ok": False,
                    "error": t(lang, "drive_unsupported", mime=mime),
                }

            if mime in SUPPORTED_EXPORT_MIMES:
                export_mime = SUPPORTED_EXPORT_MIMES[mime]
                req = svc.files().export_media(fileId=file_id, mimeType=export_mime)
                raw_bytes = _download_request_bytes(req, MAX_DRIVE_BINARY_BYTES, too_large_msg)
                text = raw_bytes.decode("utf-8", errors="replace").strip()
                truncated = len(text) > MAX_TOOL_TEXT_CHARS
                return {
                    "ok": True,
                    "id": file_id,
                    "name": name,
                    "mimeType": mime,
                    "content": text[:MAX_TOOL_TEXT_CHARS],
                    "truncated": truncated,
                }

            if size_bytes > MAX_DRIVE_BINARY_BYTES:
                return {"ok": False, "error": too_large_msg}

            req = svc.files().get_media(fileId=file_id)
            raw_bytes = _download_request_bytes(req, MAX_DRIVE_BINARY_BYTES, too_large_msg)

            if mime == "application/pdf":
                text, truncated = _extract_pdf_text(raw_bytes, MAX_TOOL_TEXT_CHARS)
            else:
                decoded = raw_bytes.decode("utf-8", errors="replace").strip()
                truncated = len(decoded) > MAX_TOOL_TEXT_CHARS
                text = decoded[:MAX_TOOL_TEXT_CHARS]

            return {
                "ok": True,
                "id": file_id,
                "name": name,
                "mimeType": mime,
                "content": text,
                "truncated": truncated,
            }

        try:
            return await run_google_call(
                ctx.settings, "drive", "v3", _read, service_factory=service_factory
            )
        except FileTooLargeError as exc:
            return {"ok": False, "error": str(exc)}
        except GoogleAuthError as exc:
            return auth_error_result(exc)

    async def handle_read_sheet_range(
        args: dict[str, Any], ctx: ToolContext
    ) -> dict[str, Any]:
        spreadsheet_id = str(args.get("spreadsheet_id", "")).strip()
        range_name = str(args.get("range_name", "")).strip()
        if not spreadsheet_id or not range_name:
            return {"ok": False, "error": "spreadsheet_id and range_name are required."}

        try:
            resp = await run_google_call(
                ctx.settings,
                "sheets",
                "v4",
                lambda svc: (
                    svc.spreadsheets()
                    .values()
                    .get(spreadsheetId=spreadsheet_id, range=range_name)
                    .execute()
                ),
                service_factory=service_factory,
            )
        except GoogleAuthError as exc:
            return auth_error_result(exc)

        values: list[list[Any]] = resp.get("values", [])
        trimmed_rows: list[list[Any]] = []
        char_budget = 0
        truncated = False
        for row in values:
            row_str = json.dumps(row, ensure_ascii=False)
            if char_budget + len(row_str) > MAX_TOOL_TEXT_CHARS:
                truncated = True
                break
            trimmed_rows.append(row)
            char_budget += len(row_str)

        return {
            "ok": True,
            "spreadsheet_id": spreadsheet_id,
            "range": resp.get("range", range_name),
            "values": trimmed_rows,
            "truncated": truncated,
        }

    async def handle_append_sheet_row(
        args: dict[str, Any], ctx: ToolContext
    ) -> dict[str, Any]:
        spreadsheet_id = str(args.get("spreadsheet_id", "")).strip()
        range_name = str(args.get("range_name", "")).strip()
        values = args.get("values")
        if not spreadsheet_id or not range_name or not isinstance(values, list) or not values:
            return {
                "ok": False,
                "error": "spreadsheet_id, range_name, and non-empty values list are required.",
            }

        try:
            resp = await run_google_call(
                ctx.settings,
                "sheets",
                "v4",
                lambda svc: (
                    svc.spreadsheets()
                    .values()
                    .append(
                        spreadsheetId=spreadsheet_id,
                        range=range_name,
                        valueInputOption="USER_ENTERED",
                        insertDataOption="INSERT_ROWS",
                        body={"values": [values]},
                    )
                    .execute()
                ),
                service_factory=service_factory,
            )
        except GoogleAuthError as exc:
            return auth_error_result(exc)

        updates = resp.get("updates", {})
        return {
            "ok": True,
            "spreadsheet_id": spreadsheet_id,
            "updated_range": updates.get("updatedRange", range_name),
            "updated_rows": updates.get("updatedRows", 1),
        }

    registry.register(
        ToolSpec(
            name="search_contacts",
            description="Search Google Contacts by name, email, or phone.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Name, email, or phone."},
                    "max_results": {"type": "integer", "description": "1..10 (default 5)."},
                },
                "required": ["query"],
            },
            risk_tier=RiskTier.READ,
            handler=handle_search_contacts,
        )
    )

    registry.register(
        ToolSpec(
            name="search_drive_files",
            description="Search non-trashed Google Drive files by name or text.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search keyword."},
                    "max_results": {"type": "integer", "description": "1..15 (default 8)."},
                },
                "required": ["query"],
            },
            risk_tier=RiskTier.READ,
            handler=handle_search_drive_files,
        )
    )

    registry.register(
        ToolSpec(
            name="read_drive_file",
            description="Read Google Doc/Sheet/Slides, PDF, or text file from Drive (max 5 MB).",
            parameters={
                "type": "object",
                "properties": {"file_id": {"type": "string", "description": "Drive file ID."}},
                "required": ["file_id"],
            },
            risk_tier=RiskTier.READ,
            handler=handle_read_drive_file,
        )
    )

    registry.register(
        ToolSpec(
            name="read_sheet_range",
            description="Read a Google Sheets A1 range (e.g. Sheet1!A1:F30).",
            parameters={
                "type": "object",
                "properties": {
                    "spreadsheet_id": {"type": "string", "description": "Spreadsheet ID."},
                    "range_name": {"type": "string", "description": "A1 range notation."},
                },
                "required": ["spreadsheet_id", "range_name"],
            },
            risk_tier=RiskTier.READ,
            handler=handle_read_sheet_range,
        )
    )

    registry.register(
        ToolSpec(
            name="append_sheet_row",
            description="Append one row to a Google Sheet (USER_ENTERED).",
            parameters={
                "type": "object",
                "properties": {
                    "spreadsheet_id": {"type": "string", "description": "Spreadsheet ID."},
                    "range_name": {"type": "string", "description": "Target sheet/range."},
                    "values": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Row cell values.",
                    },
                },
                "required": ["spreadsheet_id", "range_name", "values"],
            },
            risk_tier=RiskTier.SAFE_WRITE,
            handler=handle_append_sheet_row,
        )
    )

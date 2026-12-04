"""Shared OAuth 2.0 credential loading, thread-safe service builder, and error handling."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import google_auth_httplib2
import httplib2
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2.credentials import Credentials
from googleapiclient import discovery

from config import Settings
from core.i18n import t

GOOGLE_SCOPES: tuple[str, ...] = (
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/tasks",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/contacts.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/spreadsheets",
)

_TOKEN_LOCK = asyncio.Lock()

ServiceFactory = Callable[[str, str, Credentials], Any]


class GoogleAuthError(RuntimeError):
    """Raised when Google Workspace OAuth credentials are missing, invalid, or revoked."""


def is_google_workspace_configured(settings: Settings) -> bool:
    """Return True if the local OAuth token file exists."""
    return settings.google_token_path.is_file()


def _write_token_atomic(token_path: Path, token_json: str) -> None:
    token_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = token_path.with_suffix(".json.tmp")
    tmp_path.write_text(token_json, encoding="utf-8")
    os.replace(tmp_path, token_path)
    if os.name == "posix":
        try:
            os.chmod(token_path, 0o600)
        except OSError:
            pass


async def get_credentials(settings: Settings) -> Credentials:
    """Load and auto-refresh Google OAuth credentials without blocking the event loop."""
    lang = settings.bot_language
    token_path = settings.google_token_path
    if not token_path.is_file():
        raise GoogleAuthError(t(lang, "gauth_missing"))

    async with _TOKEN_LOCK:
        try:
            creds = await asyncio.to_thread(
                Credentials.from_authorized_user_file,
                str(token_path),
                list(GOOGLE_SCOPES),
            )
        except (ValueError, OSError) as exc:
            raise GoogleAuthError(t(lang, "gauth_invalid")) from exc

        if not creds.valid:
            if creds.expired and creds.refresh_token:
                try:
                    await asyncio.to_thread(creds.refresh, GoogleAuthRequest())
                    await asyncio.to_thread(_write_token_atomic, token_path, creds.to_json())
                except (RefreshError, OSError, ValueError) as exc:
                    raise GoogleAuthError(t(lang, "gauth_revoked")) from exc
            else:
                raise GoogleAuthError(t(lang, "gauth_no_refresh"))

        return creds


def build_google_service(api_name: str, api_version: str, creds: Credentials) -> Any:
    """Build a per-call thread-safe Google API service client (no discovery cache)."""
    auth_http = google_auth_httplib2.AuthorizedHttp(creds, http=httplib2.Http(timeout=15))
    return discovery.build(
        api_name,
        api_version,
        http=auth_http,
        cache_discovery=False,
    )


async def run_google_call(
    settings: Settings,
    api_name: str,
    api_version: str,
    fn: Callable[[Any], Any],
    service_factory: ServiceFactory | None = None,
) -> Any:
    """Execute a blocking Google API call inside asyncio.to_thread with RefreshError mapping."""
    creds = await get_credentials(settings)
    factory = service_factory or build_google_service

    def _worker() -> Any:
        service = factory(api_name, api_version, creds)
        return fn(service)

    try:
        return await asyncio.to_thread(_worker)
    except RefreshError as exc:
        raise GoogleAuthError(t(settings.bot_language, "gauth_revoked")) from exc


def auth_error_result(exc: GoogleAuthError) -> dict[str, Any]:
    return {"ok": False, "auth_required": True, "error": str(exc)}

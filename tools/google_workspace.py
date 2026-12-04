"""Backward-compatible wrapper re-exporting the modular tools.google package."""

from __future__ import annotations

from google.oauth2.credentials import Credentials

from tools.google import (  # noqa: F401
    GOOGLE_SCOPES,
    GoogleAuthError,
    build_google_service,
    fetch_workspace_digest_summary,
    get_credentials,
    is_google_workspace_configured,
    register_google_workspace_tools,
)

__all__ = [
    "Credentials",
    "GOOGLE_SCOPES",
    "GoogleAuthError",
    "build_google_service",
    "fetch_workspace_digest_summary",
    "get_credentials",
    "is_google_workspace_configured",
    "register_google_workspace_tools",
]

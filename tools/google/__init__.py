"""Modular Google Workspace package (Calendar, Tasks, Gmail, Contacts, Drive, Sheets)."""

from __future__ import annotations

from config import Settings
from core.registry import ToolRegistry
from tools.google.auth import (
    GOOGLE_SCOPES,
    GoogleAuthError,
    ServiceFactory,
    build_google_service,
    get_credentials,
    is_google_workspace_configured,
)
from tools.google.calendar import register_calendar_tools
from tools.google.digest import fetch_workspace_digest_summary
from tools.google.drive_sheets_contacts import register_drive_sheets_contacts_tools
from tools.google.gmail import register_gmail_tools
from tools.google.tasks import register_tasks_tools


def register_google_workspace_tools(
    registry: ToolRegistry,
    service_factory: ServiceFactory | None = None,
    settings: Settings | None = None,
) -> None:
    """Register all Google Workspace tools into the shared registry."""
    register_calendar_tools(registry, service_factory=service_factory, settings=settings)
    register_tasks_tools(registry, service_factory=service_factory)
    register_gmail_tools(registry, service_factory=service_factory)
    register_drive_sheets_contacts_tools(registry, service_factory=service_factory)


__all__ = [
    "GOOGLE_SCOPES",
    "GoogleAuthError",
    "build_google_service",
    "fetch_workspace_digest_summary",
    "get_credentials",
    "is_google_workspace_configured",
    "register_google_workspace_tools",
]

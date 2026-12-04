"""Modular tool registration entrypoint."""

from __future__ import annotations

from config import Settings
from core.registry import ToolRegistry
from tools.google_workspace import register_google_workspace_tools
from tools.memory import register_memory_tools
from tools.obsidian import register_obsidian_tools
from tools.reminders import register_reminder_tools
from tools.vm_monitor import register_vm_monitor_tools


def register_all_tools(
    registry: ToolRegistry, settings: Settings | None = None
) -> None:
    """Register all tool modules into the shared registry."""
    register_obsidian_tools(registry, settings=settings)
    register_reminder_tools(registry)
    register_vm_monitor_tools(registry, settings=settings)
    register_google_workspace_tools(registry, settings=settings)
    register_memory_tools(registry)

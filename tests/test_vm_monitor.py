"""Unit tests for VM monitor metrics parser and safe service restart policy."""

from __future__ import annotations

import httpx

from core.db import Database
from core.media import TurnMediaContext
from core.registry import ToolContext, ToolRegistry
from tools.vm_monitor import parse_proc_meminfo, register_vm_monitor_tools


def test_parse_proc_meminfo() -> None:
    sample = (
        "MemTotal:         856064 kB\n"
        "MemFree:           34816 kB\n"
        "MemAvailable:     557056 kB\n"
        "SwapTotal:       1048576 kB\n"
        "SwapFree:        1048576 kB\n"
    )
    parsed = parse_proc_meminfo(sample)
    assert parsed["ram_total_mib"] == 836.0
    assert parsed["ram_available_mib"] == 544.0
    assert parsed["swap_total_mib"] == 1024.0
    assert parsed["swap_used_mib"] == 0.0


async def test_restart_service_blocks_protected_services_and_allows_self_shutdown(
    sample_settings,
) -> None:
    registry = ToolRegistry()
    register_vm_monitor_tools(registry, settings=sample_settings)
    check_spec = registry.get("check_service_status")
    restart_spec = registry.get("restart_service")
    assert check_spec is not None and restart_spec is not None

    shutdown_called = False

    def trigger_shutdown() -> None:
        nonlocal shutdown_called
        shutdown_called = True

    db = Database(sample_settings.db_path)
    await db.connect()
    try:
        async with httpx.AsyncClient() as http_client:
            ctx = ToolContext(
                chat_id=10,
                db=db,
                settings=sample_settings,
                http_client=http_client,
                media=TurnMediaContext(),
                request_shutdown=trigger_shutdown,
            )

            blocked_status = await check_spec.handler(
                {"service_name": "protected-worker.service"}, ctx
            )
            assert blocked_status["ok"] is False

            blocked_restart = await restart_spec.handler(
                {"service_name": "protected-worker.service"}, ctx
            )
            assert blocked_restart["ok"] is False
            assert shutdown_called is False

            self_restart = await restart_spec.handler(
                {"service_name": "telegram-assistant.service"}, ctx
            )
            assert self_restart["ok"] is True
            assert shutdown_called is True
    finally:
        await db.close()

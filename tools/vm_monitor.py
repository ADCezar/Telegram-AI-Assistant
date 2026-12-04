"""Lightweight Linux VM health & systemd status monitor."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
from pathlib import Path
from typing import Any

from config import DEFAULT_ALLOWED_RESTART_SERVICES, Settings, is_blocked_service
from core.i18n import t
from core.registry import RiskTier, ToolContext, ToolRegistry, ToolSpec

SERVICE_NAME_RE = re.compile(r"^[a-zA-Z0-9_.@-]+$")


def parse_proc_meminfo(raw: str) -> dict[str, float]:
    """Parse /proc/meminfo contents into MiB and percentage metrics."""
    kb_values: dict[str, int] = {}
    for line in raw.splitlines():
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        parts = rest.strip().split()
        if parts and parts[0].isdigit():
            kb_values[key.strip()] = int(parts[0])

    total_kb = kb_values.get("MemTotal", 0)
    avail_kb = kb_values.get("MemAvailable", kb_values.get("MemFree", 0))
    used_kb = max(0, total_kb - avail_kb)
    swap_total_kb = kb_values.get("SwapTotal", 0)
    swap_free_kb = kb_values.get("SwapFree", 0)
    swap_used_kb = max(0, swap_total_kb - swap_free_kb)

    ram_pct = round((used_kb / total_kb) * 100.0, 1) if total_kb > 0 else 0.0
    return {
        "ram_total_mib": round(total_kb / 1024.0, 1),
        "ram_used_mib": round(used_kb / 1024.0, 1),
        "ram_available_mib": round(avail_kb / 1024.0, 1),
        "ram_used_percent": ram_pct,
        "swap_total_mib": round(swap_total_kb / 1024.0, 1),
        "swap_used_mib": round(swap_used_kb / 1024.0, 1),
    }


def read_vm_metrics() -> dict[str, Any]:
    """Collect RAM, swap, disk, uptime, and load average using stdlib + /proc."""
    metrics: dict[str, Any] = {}

    meminfo_path = Path("/proc/meminfo")
    if meminfo_path.exists():
        metrics.update(parse_proc_meminfo(meminfo_path.read_text(encoding="utf-8")))

    uptime_path = Path("/proc/uptime")
    if uptime_path.exists():
        first = uptime_path.read_text(encoding="utf-8").split()[0]
        uptime_sec = float(first)
        hours = int(uptime_sec // 3600)
        minutes = int((uptime_sec % 3600) // 60)
        metrics["uptime"] = f"{hours}h {minutes}m"

    if hasattr(os, "getloadavg"):
        load1, load5, load15 = os.getloadavg()
        metrics["load_avg"] = f"{load1:.2f}, {load5:.2f}, {load15:.2f}"

    disk = shutil.disk_usage("/")
    metrics["disk_total_gib"] = round(disk.total / (1024**3), 2)
    metrics["disk_used_gib"] = round(disk.used / (1024**3), 2)
    metrics["disk_free_gib"] = round(disk.free / (1024**3), 2)
    metrics["disk_used_percent"] = round((disk.used / disk.total) * 100.0, 1) if disk.total else 0.0
    return metrics


def _default_service_name(settings: Settings | None) -> str:
    if settings is not None and settings.allowed_restart_services:
        return sorted(settings.allowed_restart_services)[0]
    return DEFAULT_ALLOWED_RESTART_SERVICES


async def _handle_get_vm_health(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    return {"ok": True, **read_vm_metrics()}


async def _handle_check_service_status(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    default_service = _default_service_name(ctx.settings)
    service = str(args.get("service_name", default_service)).strip() or default_service
    if not SERVICE_NAME_RE.fullmatch(service):
        return {"ok": False, "error": "Invalid systemd service name."}
    if is_blocked_service(service, ctx.settings.blocked_services):
        return {
            "ok": False,
            "error": f"Access to service '{service}' is disabled by BLOCKED_SERVICES policy.",
        }

    try:
        proc = await asyncio.create_subprocess_exec(
            "systemctl",
            "show",
            service,
            "--property=ActiveState,SubState,MemoryCurrent,ExecMainStartTimestamp",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=5.0)
    except FileNotFoundError:
        return {"ok": False, "error": "systemctl is not available on this host."}
    except asyncio.TimeoutError:
        return {"ok": False, "error": "Timed out querying systemd."}

    if proc.returncode != 0:
        err = stderr.decode("utf-8", errors="replace").strip()
        return {"ok": False, "error": err or f"systemctl exited with {proc.returncode}"}

    parsed: dict[str, str] = {}
    for line in stdout.decode("utf-8", errors="replace").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            parsed[k] = v

    mem_raw = parsed.get("MemoryCurrent", "")
    if mem_raw.isdigit():
        parsed["MemoryCurrentMiB"] = f"{round(int(mem_raw) / (1024 * 1024), 1)}"

    return {"ok": True, "service": service, **parsed}


async def _handle_restart_service(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    default_service = _default_service_name(ctx.settings)
    service = str(args.get("service_name", default_service)).strip() or default_service
    if is_blocked_service(service, ctx.settings.blocked_services):
        return {
            "ok": False,
            "error": f"Service '{service}' cannot be restarted (blocked by policy).",
        }
    if service not in ctx.settings.allowed_restart_services:
        return {
            "ok": False,
            "error": f"Service '{service}' is not in ALLOWED_RESTART_SERVICES.",
        }
    if ctx.request_shutdown is None:
        return {"ok": False, "error": "Self-restart callback is unavailable."}

    ctx.request_shutdown()
    return {
        "ok": True,
        "message": t(ctx.settings.bot_language, "vm_restarting", service=service),
    }


def register_vm_monitor_tools(
    registry: ToolRegistry, settings: Settings | None = None
) -> None:
    """Register VM health and systemd monitoring tools."""
    default_service = _default_service_name(settings)
    lang = settings.bot_language if settings is not None else "en"

    def _describe_restart(args: dict[str, Any]) -> str:
        service = str(args.get("service_name", default_service)).strip() or default_service
        return t(lang, "vm_restart_confirm", service=service)

    registry.register(
        ToolSpec(
            name="get_vm_health",
            description="Check host RAM, swap, disk usage, uptime, and load average.",
            parameters={"type": "object", "properties": {}},
            risk_tier=RiskTier.READ,
            handler=_handle_get_vm_health,
        )
    )

    registry.register(
        ToolSpec(
            name="check_service_status",
            description="Check read-only systemd status and memory usage for a service.",
            parameters={
                "type": "object",
                "properties": {
                    "service_name": {
                        "type": "string",
                        "description": f"systemd unit name (default {default_service}).",
                    }
                },
            },
            risk_tier=RiskTier.READ,
            handler=_handle_check_service_status,
        )
    )

    registry.register(
        ToolSpec(
            name="restart_service",
            description=(
                f"Gracefully restart an allowlisted service (e.g. {default_service}) "
                "after explicit Telegram button confirmation."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "service_name": {
                        "type": "string",
                        "description": f"Allowlisted service name (e.g. {default_service}).",
                    }
                },
                "required": ["service_name"],
            },
            risk_tier=RiskTier.CONFIRMED,
            handler=_handle_restart_service,
            describe_confirmation=_describe_restart,
        )
    )

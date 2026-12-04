"""Long-term user memory tools backed by SQLite user_facts."""

from __future__ import annotations

from typing import Any

from core.registry import RiskTier, ToolContext, ToolRegistry, ToolSpec


def register_memory_tools(registry: ToolRegistry) -> None:
    """Register persistent user_facts tools."""

    async def handle_remember_fact(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        key = str(args.get("key", "")).strip()
        value = str(args.get("value", "")).strip()
        if not key or not value:
            return {"ok": False, "error": "key and value are required."}
        await ctx.db.upsert_fact(key, value)
        return {"ok": True, "key": key.lower(), "value": value[:500]}

    async def handle_forget_fact(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        key = str(args.get("key", "")).strip()
        if not key:
            return {"ok": False, "error": "key is required."}
        deleted = await ctx.db.delete_fact(key)
        return {"ok": True, "key": key.lower(), "deleted": deleted}

    registry.register(
        ToolSpec(
            name="remember_fact",
            description="Save or update a persistent fact (Sheet ID, preference, project detail).",
            parameters={
                "type": "object",
                "properties": {
                    "key": {"type": "string", "description": "Short key (e.g. expenses_sheet_id)."},
                    "value": {"type": "string", "description": "Fact value to remember."},
                },
                "required": ["key", "value"],
            },
            risk_tier=RiskTier.SAFE_WRITE,
            handler=handle_remember_fact,
        )
    )

    registry.register(
        ToolSpec(
            name="forget_fact",
            description="Delete a saved long-term user fact by key.",
            parameters={
                "type": "object",
                "properties": {"key": {"type": "string", "description": "Fact key."}},
                "required": ["key"],
            },
            risk_tier=RiskTier.SAFE_WRITE,
            handler=handle_forget_fact,
        )
    )

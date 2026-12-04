"""Tool registry, risk tier classification, and execution context."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import IntEnum
from typing import TYPE_CHECKING, Any

import httpx

if TYPE_CHECKING:
    from telegram.ext import JobQueue

    from config import Settings
    from core.db import Database
    from core.media import TurnMediaContext


class RiskTier(IntEnum):
    """Risk classification governing automatic vs. confirmed tool execution."""

    READ = 0
    SAFE_WRITE = 1
    CONFIRMED = 2


@dataclass(slots=True)
class ToolContext:
    """Dependencies injected into tool handlers during execution."""

    chat_id: int
    db: Database
    settings: Settings
    http_client: httpx.AsyncClient
    media: TurnMediaContext
    job_queue: JobQueue | None = None
    request_shutdown: Callable[[], None] | None = None


ToolHandler = Callable[[dict[str, Any], ToolContext], Awaitable[dict[str, Any]]]
ConfirmDescriber = Callable[[dict[str, Any]], str]


@dataclass(slots=True)
class ToolSpec:
    """Declarative specification for a Gemini Function Calling tool."""

    name: str
    description: str
    parameters: dict[str, Any]
    risk_tier: RiskTier
    handler: ToolHandler
    describe_confirmation: ConfirmDescriber | None = None

    def to_gemini_declaration(self) -> dict[str, Any]:
        return {
            "type": "function",
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }


class ToolRegistry:
    """Registry holding all modular tools exposed to the Gemini agent."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if spec.risk_tier == RiskTier.CONFIRMED and spec.describe_confirmation is None:
            raise ValueError(
                f"CONFIRMED tool '{spec.name}' must define describe_confirmation."
            )
        if spec.name in self._tools:
            raise ValueError(f"Duplicate tool registration: '{spec.name}'")
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def list_names(self) -> list[str]:
        return list(self._tools.keys())

    def to_gemini_tools(self) -> list[dict[str, Any]]:
        return [spec.to_gemini_declaration() for spec in self._tools.values()]

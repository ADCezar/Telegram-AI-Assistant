"""Unit tests for Gemini Interactions manual Function Calling loop and confirmations."""

from __future__ import annotations

from types import SimpleNamespace

import httpx

from core.agent import AgentRunner
from core.confirmations import ConfirmationManager
from core.db import Database
from core.media import TurnMediaContext
from core.registry import RiskTier, ToolContext, ToolRegistry, ToolSpec


class FakeInteractionsResource:
    """Mock async interactions.create supporting multi-hop tool calls and error fallback."""

    def __init__(self, responses: list[object]) -> None:
        self._responses = list(responses)
        self.calls: list[dict] = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        next_item = self._responses.pop(0)
        if isinstance(next_item, Exception):
            raise next_item
        return next_item


def _make_fake_client(responses: list[object]) -> tuple[SimpleNamespace, FakeInteractionsResource]:
    resource = FakeInteractionsResource(responses)
    client = SimpleNamespace(aio=SimpleNamespace(interactions=resource))
    return client, resource


async def test_agent_executes_read_tool_and_returns_final_text(sample_settings) -> None:
    db = Database(sample_settings.db_path)
    await db.connect()

    registry = ToolRegistry()
    executed: list[dict] = []

    async def get_health(args, ctx):
        executed.append(args)
        return {"ok": True, "ram_available_mib": 500}

    registry.register(
        ToolSpec(
            name="get_vm_health",
            description="Check VM health",
            parameters={"type": "object", "properties": {}},
            risk_tier=RiskTier.READ,
            handler=get_health,
        )
    )

    step_call = SimpleNamespace(
        type="function_call", id="call_1", name="get_vm_health", arguments={}
    )
    hop1 = SimpleNamespace(id="int_1", steps=[step_call], output_text=None)
    hop2 = SimpleNamespace(id="int_2", steps=[], output_text="VM has 500 MiB RAM available.")
    fake_client, resource = _make_fake_client([hop1, hop2])

    runner = AgentRunner(
        settings=sample_settings,
        db=db,
        registry=registry,
        confirmations=ConfirmationManager(db, sample_settings),
        genai_client=fake_client,  # type: ignore[arg-type]
    )

    try:
        async with httpx.AsyncClient() as http_client:
            tool_ctx = ToolContext(
                chat_id=10,
                db=db,
                settings=sample_settings,
                http_client=http_client,
                media=TurnMediaContext(),
            )
            reply = await runner.run_turn(10, "How is RAM?", TurnMediaContext(), tool_ctx)

        assert reply.text == "VM has 500 MiB RAM available."
        assert reply.pending_confirmations == []
        assert len(executed) == 1
        assert resource.calls[1]["previous_interaction_id"] == "int_1"
        assert resource.calls[1]["input"][0]["type"] == "function_result"
    finally:
        await db.close()


async def test_agent_pauses_tier2_tool_for_confirmation_then_executes(sample_settings) -> None:
    db = Database(sample_settings.db_path)
    await db.connect()

    registry = ToolRegistry()
    deleted_paths: list[str] = []

    async def delete_note(args, ctx):
        deleted_paths.append(args["path"])
        return {"ok": True, "message": "Deleted."}

    registry.register(
        ToolSpec(
            name="delete_obsidian_note",
            description="Delete a note",
            parameters={
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
            risk_tier=RiskTier.CONFIRMED,
            handler=delete_note,
            describe_confirmation=lambda a: f"Delete `{a['path']}`?",
        )
    )

    step_call = SimpleNamespace(
        type="function_call",
        id="call_del",
        name="delete_obsidian_note",
        arguments={"path": "00_Inbox/temp.md"},
    )
    hop1 = SimpleNamespace(id="int_a", steps=[step_call], output_text=None)
    # Empty output_text should trigger confirm_pending_fallback instead of "Done."
    hop2 = SimpleNamespace(id="int_b", steps=[], output_text=None)
    fake_client, _ = _make_fake_client([hop1, hop2])

    confirmations = ConfirmationManager(db, sample_settings)
    runner = AgentRunner(
        settings=sample_settings,
        db=db,
        registry=registry,
        confirmations=confirmations,
        genai_client=fake_client,  # type: ignore[arg-type]
    )

    try:
        async with httpx.AsyncClient() as http_client:
            tool_ctx = ToolContext(
                chat_id=10,
                db=db,
                settings=sample_settings,
                http_client=http_client,
                media=TurnMediaContext(),
            )
            reply = await runner.run_turn(10, "Delete temp.md", TurnMediaContext(), tool_ctx)

            assert deleted_paths == []
            assert len(reply.pending_confirmations) == 1
            assert "confirm or cancel" in reply.text.lower()
            _, keyboard = reply.pending_confirmations[0]
            confirm_data = keyboard.inline_keyboard[0][0].callback_data
            assert confirm_data is not None
            action, _, token = confirm_data.partition(":")

            ok, status_msg = await confirmations.process_callback(
                action=action,
                token=token,
                chat_id=10,
                registry=registry,
                tool_ctx=tool_ctx,
            )
            assert ok is True
            assert deleted_paths == ["00_Inbox/temp.md"]
            assert "Executed" in status_msg
    finally:
        await db.close()


async def test_agent_falls_back_when_previous_interaction_id_fails(sample_settings) -> None:
    db = Database(sample_settings.db_path)
    await db.connect()
    await db.add_message(10, "user", "Hello", max_messages=12)
    await db.add_message(10, "assistant", "Hi! How can I help?", max_messages=12)
    await db.update_session(10, last_interaction_id="expired_id", turn_count=2)

    registry = ToolRegistry()
    fake_client, resource = _make_fake_client(
        [
            RuntimeError("Interaction not found"),
            SimpleNamespace(id="fresh_int", steps=[], output_text="Got it, continuing."),
        ]
    )

    runner = AgentRunner(
        settings=sample_settings,
        db=db,
        registry=registry,
        confirmations=ConfirmationManager(db, sample_settings),
        genai_client=fake_client,  # type: ignore[arg-type]
    )

    try:
        async with httpx.AsyncClient() as http_client:
            tool_ctx = ToolContext(
                chat_id=10,
                db=db,
                settings=sample_settings,
                http_client=http_client,
                media=TurnMediaContext(),
            )
            reply = await runner.run_turn(10, "Continue", TurnMediaContext(), tool_ctx)

        assert reply.text == "Got it, continuing."
        assert resource.calls[0]["previous_interaction_id"] == "expired_id"
        assert "previous_interaction_id" not in resource.calls[1]
        assert "<recent_conversation_context>" in resource.calls[1]["input"]
    finally:
        await db.close()


async def test_agent_503_fallbacks_to_next_model_with_tools_and_history(sample_settings) -> None:
    db = Database(sample_settings.db_path)
    await db.connect()
    await db.add_message(10, "user", "My name is Alex.", max_messages=12)
    await db.add_message(10, "assistant", "Hi, Alex!", max_messages=12)

    registry = ToolRegistry()

    async def get_health(args, ctx):
        return {"ok": True, "ram_available_mib": 480}

    registry.register(
        ToolSpec(
            name="get_vm_health",
            description="Check VM health",
            parameters={"type": "object", "properties": {}},
            risk_tier=RiskTier.READ,
            handler=get_health,
        )
    )

    step_call = SimpleNamespace(
        type="function_call", id="call_fb", name="get_vm_health", arguments={}
    )
    fake_client, resource = _make_fake_client(
        [
            RuntimeError("503 service_unavailable: high demand"),
            SimpleNamespace(id="fb_int_1", steps=[step_call], output_text=None),
            SimpleNamespace(id="fb_int_2", steps=[], output_text="Free RAM: 480 MiB."),
        ]
    )

    runner = AgentRunner(
        settings=sample_settings,
        db=db,
        registry=registry,
        confirmations=ConfirmationManager(db, sample_settings),
        genai_client=fake_client,  # type: ignore[arg-type]
    )

    try:
        async with httpx.AsyncClient() as http_client:
            tool_ctx = ToolContext(
                chat_id=10,
                db=db,
                settings=sample_settings,
                http_client=http_client,
                media=TurnMediaContext(),
            )
            reply = await runner.run_turn(10, "How is RAM?", TurnMediaContext(), tool_ctx)

        assert reply.text == "Free RAM: 480 MiB."
        assert reply.model_used == "gemini-3.8-flash"
        assert reply.fallback_from == "gemini-4-hydrogen"
        assert resource.calls[0]["model"] == "gemini-4-hydrogen"
        assert resource.calls[1]["model"] == "gemini-3.8-flash"
        assert resource.calls[2]["model"] == "gemini-3.8-flash"
        assert "<recent_conversation_context>" in resource.calls[1]["input"]
        assert resource.calls[1]["tools"][0]["name"] == "get_vm_health"
    finally:
        await db.close()


async def test_agent_429_and_timeout_chain_to_third_model_and_override(sample_settings) -> None:
    db = Database(sample_settings.db_path)
    await db.connect()

    registry = ToolRegistry()
    fake_client, resource = _make_fake_client(
        [
            RuntimeError("429 RESOURCE_EXHAUSTED"),
            TimeoutError("Request timed out"),
            SimpleNamespace(id="lite_1", steps=[], output_text="Quick reply."),
            RuntimeError("503 Unavailable"),
            SimpleNamespace(id="hyd_1", steps=[], output_text="Resolved via fallback."),
        ]
    )

    runner = AgentRunner(
        settings=sample_settings,
        db=db,
        registry=registry,
        confirmations=ConfirmationManager(db, sample_settings),
        genai_client=fake_client,  # type: ignore[arg-type]
    )

    try:
        async with httpx.AsyncClient() as http_client:
            tool_ctx = ToolContext(
                chat_id=10,
                db=db,
                settings=sample_settings,
                http_client=http_client,
                media=TurnMediaContext(),
            )
            reply1 = await runner.run_turn(10, "Hi", TurnMediaContext(), tool_ctx)
            assert reply1.model_used == "gemini-3.5-flash-lite"
            assert reply1.fallback_from == "gemini-4-hydrogen"
            assert [c["model"] for c in resource.calls[:3]] == [
                "gemini-4-hydrogen",
                "gemini-3.8-flash",
                "gemini-3.5-flash-lite",
            ]

            reply2 = await runner.run_turn(
                10,
                "Analyze this",
                TurnMediaContext(),
                tool_ctx,
                model_override="gemini-4-neon",
            )
            assert reply2.model_used == "gemini-4-hydrogen"
            assert reply2.fallback_from == "gemini-4-neon"
            assert resource.calls[3]["model"] == "gemini-4-neon"
            assert resource.calls[4]["model"] == "gemini-4-hydrogen"
    finally:
        await db.close()

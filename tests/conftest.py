"""Shared pytest fixtures for unit tests."""

from __future__ import annotations

from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from config import Settings


@pytest.fixture()
def sample_settings(tmp_path: Path) -> Settings:
    return Settings(
        telegram_bot_token="123456:TEST_TELEGRAM_TOKEN",
        allowed_user_id=999001,
        gemini_api_key="TEST_GEMINI_API_KEY",
        gemini_model="gemini-4-hydrogen",
        github_token="ghp_TEST_GITHUB_TOKEN",
        github_repo="owner/obsidian-vault",
        github_branch="main",
        timezone_name="Europe/Bucharest",
        tz=ZoneInfo("Europe/Bucharest"),
        digest_hour=8,
        digest_minute=0,
        session_ttl_minutes=120,
        max_memory_messages=12,
        db_path=tmp_path / "assistant.db",
        allowed_restart_services=frozenset({"telegram-assistant.service"}),
        gemini_fallback_models=("gemini-3.8-flash", "gemini-3.5-flash-lite"),
        google_credentials_path=tmp_path / "credentials.json",
        google_token_path=tmp_path / "token.json",
        bot_language="en",
        assistant_owner_name="",
        obsidian_folders=("00_Inbox", "01_Projects", "02_Notes", "03_Resources"),
        obsidian_quick_tasks_path="00_Inbox/Quick_Tasks.md",
        blocked_services=frozenset({"protected-worker"}),
    )

"""Unit tests for config, auth gate, path safety, and SSRF URL filtering."""

from __future__ import annotations

import socket
from types import SimpleNamespace

import pytest

from config import (
    extract_model_override,
    load_settings,
    parse_allowed_services,
    parse_blocked_services,
    parse_bot_language,
    parse_digest_time,
    parse_fallback_models,
    parse_obsidian_folders,
    resolve_model_alias,
    sanitize_error,
)
from core.auth import is_authorized
from tools.obsidian import InvalidVaultPathError, is_safe_public_url, validate_vault_path


def test_auth_gate_allows_only_configured_user() -> None:
    allowed_update = SimpleNamespace(effective_user=SimpleNamespace(id=999001))
    stranger_update = SimpleNamespace(effective_user=SimpleNamespace(id=111222))
    empty_update = SimpleNamespace(effective_user=None)

    assert is_authorized(allowed_update, 999001) is True
    assert is_authorized(stranger_update, 999001) is False
    assert is_authorized(empty_update, 999001) is False


def test_parse_digest_time_valid_and_invalid() -> None:
    assert parse_digest_time("08:00") == (8, 0)
    assert parse_digest_time("23:59") == (23, 59)
    with pytest.raises(ValueError):
        parse_digest_time("25:00")
    with pytest.raises(ValueError):
        parse_digest_time("8am")


def test_allowed_services_excludes_blocked_services() -> None:
    blocked = parse_blocked_services("protected-worker, legacy-db")
    services = parse_allowed_services(
        "telegram-assistant.service, protected-worker.service, legacy-db.service",
        blocked_services=blocked,
    )
    assert services == frozenset({"telegram-assistant.service"})


def test_load_settings_parses_env(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-tok")
    monkeypatch.setenv("ALLOWED_USER_ID", "42")
    monkeypatch.setenv("GEMINI_API_KEY", "gem-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    monkeypatch.setenv("GITHUB_TOKEN", "gh-tok")
    monkeypatch.setenv("GITHUB_REPO", "user/vault")
    monkeypatch.setenv("DAILY_DIGEST_TIME", "07:30")
    monkeypatch.setenv("BOT_LANGUAGE", "ro")
    monkeypatch.setenv("OBSIDIAN_FOLDERS", "00_Inbox,01_Work")
    monkeypatch.setenv("BLOCKED_SERVICES", "protected-worker")
    monkeypatch.setenv(
        "ALLOWED_RESTART_SERVICES", "telegram-assistant.service,protected-worker.service"
    )
    monkeypatch.setenv("DB_PATH", str(tmp_path / "db.sqlite"))

    cfg = load_settings(env_path=tmp_path / "nonexistent.env")
    assert cfg.gemini_model == "gemini-4-hydrogen"
    assert cfg.digest_hour == 7
    assert cfg.digest_minute == 30
    assert cfg.bot_language == "ro"
    assert cfg.obsidian_folders == ("00_Inbox", "01_Work")
    assert cfg.allowed_restart_services == frozenset({"telegram-assistant.service"})


def test_bot_language_and_folders_validation() -> None:
    assert parse_bot_language("EN") == "en"
    assert parse_bot_language("ro") == "ro"
    with pytest.raises(ValueError):
        parse_bot_language("fr")
    assert parse_obsidian_folders("00_Inbox, ../bad, 02_Study/") == ("00_Inbox", "02_Study")


def test_sanitize_error_redacts_secrets() -> None:
    err = RuntimeError("GET https://api.github.com?token=secret123 Bearer mytok123 failed: MY_KEY")
    cleaned = sanitize_error(err, secrets=("MY_KEY",))
    assert "MY_KEY" not in cleaned
    assert "mytok123" not in cleaned
    assert "secret123" not in cleaned


def test_validate_vault_path_blocks_traversal() -> None:
    assert validate_vault_path("00_Inbox/note.md") == "00_Inbox/note.md"
    bad_paths = (
        "",
        "/etc/passwd",
        "../secret.md",
        "00_Inbox/../.git/config",
        ".obsidian/app.json",
        "a\\b",
    )
    for bad in bad_paths:
        with pytest.raises(InvalidVaultPathError):
            validate_vault_path(bad)


async def test_ssrf_url_filter_blocks_internal_and_unresolvable_targets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert await is_safe_public_url("http://169.254.169.254/latest/meta-data") is False
    assert await is_safe_public_url("http://127.0.0.1:8080/admin") is False
    assert await is_safe_public_url("http://localhost/health") is False
    assert await is_safe_public_url("ftp://example.com/file") is False
    assert await is_safe_public_url("https://10.0.0.5/secret") is False
    assert await is_safe_public_url("https://8.8.8.8/article") is True

    class _LoopFail:
        async def getaddrinfo(self, *_a, **_kw):
            raise socket.gaierror("DNS failure")

    monkeypatch.setattr("tools.obsidian.asyncio.get_running_loop", lambda: _LoopFail())
    assert await is_safe_public_url("https://nonexistent.invalid/page") is False


def test_model_aliases_fallback_and_override() -> None:
    assert resolve_model_alias("neon") == "gemini-4-neon"
    assert resolve_model_alias("gemini-4-carbon") == "gemini-4-carbon"
    assert resolve_model_alias("unknown-model") is None

    model_id, rest = extract_model_override("@neon Analyze this PDF")
    assert model_id == "gemini-4-neon"
    assert rest == "Analyze this PDF"

    no_model, unchanged = extract_model_override("@unknown hello")
    assert no_model is None
    assert unchanged == "@unknown hello"

    fallbacks = parse_fallback_models(
        "gemini-4-hydrogen, gemini-3.8-flash, gemini-2.5-flash, gemini-3.8-flash",
        primary="gemini-4-hydrogen",
    )
    assert fallbacks == ("gemini-3.8-flash", "gemini-3.5-flash-lite")

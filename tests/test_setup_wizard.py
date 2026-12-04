"""Unit tests for the interactive CLI setup wizard helpers."""

from __future__ import annotations

import httpx
import pytest

from scripts.setup_wizard import (
    check_github_repo,
    check_telegram_bot,
    render_env_file,
    render_systemd_unit,
    validate_github_repo,
    validate_hhmm,
    validate_positive_int,
    validate_telegram_token,
    validate_timezone,
    write_env_file,
)


def test_wizard_validators() -> None:
    assert validate_telegram_token("1234567:ABCDEFGHIJKLMNOPQRSTUVWX") == (
        "1234567:ABCDEFGHIJKLMNOPQRSTUVWX"
    )
    with pytest.raises(ValueError):
        validate_telegram_token("not-a-token")

    assert validate_positive_int("987654", "ALLOWED_USER_ID") == 987654
    with pytest.raises(ValueError):
        validate_positive_int("-5", "ALLOWED_USER_ID")

    assert validate_github_repo("owner/vault-repo") == "owner/vault-repo"
    with pytest.raises(ValueError):
        validate_github_repo("invalid_repo")

    assert validate_timezone("Europe/Bucharest") == "Europe/Bucharest"
    with pytest.raises(ValueError):
        validate_timezone("Mars/Olympus")

    assert validate_hhmm("7:05") == "07:05"
    with pytest.raises(ValueError):
        validate_hhmm("29:00")


def test_wizard_live_checks_with_mock_http() -> None:
    def tg_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True, "result": {"username": "demo_ai_bot"}})

    with httpx.Client(transport=httpx.MockTransport(tg_handler)) as client:
        ok, msg = check_telegram_bot("123456:TEST", client=client)
        assert ok is True
        assert msg == "@demo_ai_bot"

    def gh_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"default_branch": "main", "permissions": {"pull": True, "push": True}},
        )

    with httpx.Client(transport=httpx.MockTransport(gh_handler)) as client:
        ok, msg = check_github_repo("ghp_test", "owner/vault", client=client)
        assert ok is True
        assert "default_branch=main" in msg


def test_wizard_render_and_write_env_backup(tmp_path) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text("OLD_KEY=1\n", encoding="utf-8")

    values = {
        "TELEGRAM_BOT_TOKEN": "123456:ABCDEF",
        "ALLOWED_USER_ID": "999",
        "GEMINI_API_KEY": "gem-test",
        "GITHUB_REPO": "owner/vault",
        "BOT_LANGUAGE": "en",
        "ASSISTANT_OWNER_NAME": "Alex Example",
    }
    rendered = render_env_file(values)
    assert 'ASSISTANT_OWNER_NAME="Alex Example"' in rendered
    assert "TELEGRAM_BOT_TOKEN=123456:ABCDEF" in rendered

    backup = write_env_file(env_path, values)
    assert backup is not None
    assert backup.read_text(encoding="utf-8") == "OLD_KEY=1\n"
    assert "GITHUB_REPO=owner/vault" in env_path.read_text(encoding="utf-8")


def test_render_systemd_unit() -> None:
    unit = render_systemd_unit(
        linux_user="ubuntu",
        app_dir="/home/ubuntu/telegram-ai-assistant",
    )
    assert "User=ubuntu" in unit
    assert "WorkingDirectory=/home/ubuntu/telegram-ai-assistant" in unit
    assert "ExecStart=/home/ubuntu/telegram-ai-assistant/.venv/bin/python" in unit
    assert "MemoryMax=300M" in unit

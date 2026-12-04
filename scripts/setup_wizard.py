"""Interactive CLI setup wizard for configuring Telegram-AI-Assistant."""

from __future__ import annotations

import getpass
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from dotenv import dotenv_values

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config import (  # noqa: E402
    DEFAULT_ALLOWED_RESTART_SERVICES,
    DEFAULT_BOT_LANGUAGE,
    DEFAULT_DAILY_TOKEN_WARNING_THRESHOLD,
    DEFAULT_DIGEST_TIME,
    DEFAULT_FALLBACK_MODELS,
    DEFAULT_MAX_MEMORY_MESSAGES,
    DEFAULT_MODEL,
    DEFAULT_OBSIDIAN_FOLDERS,
    DEFAULT_OBSIDIAN_QUICK_TASKS_PATH,
    DEFAULT_SESSION_TTL_MINUTES,
    MODEL_CATALOG,
    parse_bot_language,
    parse_digest_time,
    resolve_model_alias,
)

GITHUB_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
TELEGRAM_TOKEN_RE = re.compile(r"^\d{6,}:[A-Za-z0-9_-]{20,}$")
SERVICE_UNIT_RE = re.compile(r"^[A-Za-z0-9_.@-]+$")


def validate_telegram_token(raw: str) -> str:
    """Validate Telegram BotFather token format."""
    cleaned = raw.strip()
    if not TELEGRAM_TOKEN_RE.fullmatch(cleaned):
        raise ValueError("Invalid Telegram bot token format (expected '<digits>:<token>').")
    return cleaned


def validate_positive_int(raw: str, field_name: str = "value") -> int:
    """Validate a positive integer field."""
    try:
        val = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{field_name} must be an integer.") from exc
    if val <= 0:
        raise ValueError(f"{field_name} must be a positive integer.")
    return val


def validate_github_repo(raw: str) -> str:
    """Validate 'owner/repo' repository slug."""
    cleaned = raw.strip().strip("/")
    if not GITHUB_REPO_RE.fullmatch(cleaned):
        raise ValueError("GITHUB_REPO must be in 'owner/repo' format.")
    return cleaned


def validate_timezone(raw: str) -> str:
    """Validate an IANA timezone name (e.g. 'UTC', 'Europe/Bucharest')."""
    cleaned = raw.strip()
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"Unknown IANA timezone: '{cleaned}'.") from exc
    return cleaned


def validate_hhmm(raw: str) -> str:
    """Validate 24-hour HH:MM time string and return normalized HH:MM."""
    hour, minute = parse_digest_time(raw)
    return f"{hour:02d}:{minute:02d}"


def check_telegram_bot(
    token: str, *, client: httpx.Client | None = None
) -> tuple[bool, str]:
    """Verify Telegram Bot token via getMe without printing the secret."""
    url = f"https://api.telegram.org/bot{token}/getMe"
    own_client = client is None
    http = client or httpx.Client(timeout=10.0)
    try:
        resp = http.get(url)
        if resp.status_code != 200:
            return False, f"Telegram API returned HTTP {resp.status_code}."
        payload = resp.json()
        if not payload.get("ok"):
            return False, "Telegram getMe returned ok=false."
        username = payload.get("result", {}).get("username", "unknown")
        return True, f"@{username}"
    except Exception as exc:
        return False, f"Connection error: {type(exc).__name__}"
    finally:
        if own_client:
            http.close()


def check_github_repo(
    token: str, repo: str, *, client: httpx.Client | None = None
) -> tuple[bool, str]:
    """Verify GitHub PAT and repository access."""
    url = f"https://api.github.com/repos/{repo}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    own_client = client is None
    http = client or httpx.Client(timeout=10.0)
    try:
        resp = http.get(url, headers=headers)
        if resp.status_code != 200:
            return False, f"GitHub API returned HTTP {resp.status_code}."
        data = resp.json()
        perms = data.get("permissions") or {}
        if perms and not perms.get("push", False):
            return False, "Token lacks write ('Contents: Read and write') permission on repo."
        default_branch = data.get("default_branch", "main")
        return True, f"accessible (default_branch={default_branch})"
    except Exception as exc:
        return False, f"Connection error: {type(exc).__name__}"
    finally:
        if own_client:
            http.close()


def _format_env_value(value: str) -> str:
    """Quote .env value safely if it contains spaces or '#'."""
    if any(ch in value for ch in (" ", "\t", "#")):
        escaped = value.replace('"', '\\"')
        return f'"{escaped}"'
    return value


def render_env_file(values: dict[str, str]) -> str:
    """Render a clean, well-structured .env configuration string."""
    sections: list[tuple[str, tuple[str, ...]]] = [
        (
            "Telegram Bot",
            ("TELEGRAM_BOT_TOKEN", "ALLOWED_USER_ID"),
        ),
        (
            "Google Gemini API",
            (
                "GEMINI_API_KEY",
                "GEMINI_MODEL",
                "GEMINI_FALLBACK_MODELS",
                "GEMINI_TIMEOUT_SECONDS",
                "GEMINI_RETRY_ATTEMPTS",
            ),
        ),
        (
            "Obsidian GitHub Vault",
            (
                "GITHUB_TOKEN",
                "GITHUB_REPO",
                "GITHUB_BRANCH",
                "OBSIDIAN_FOLDERS",
                "OBSIDIAN_QUICK_TASKS_PATH",
            ),
        ),
        (
            "Localization & Persona",
            ("BOT_LANGUAGE", "ASSISTANT_OWNER_NAME"),
        ),
        (
            "Behavior & Scheduling",
            (
                "TIMEZONE",
                "DAILY_DIGEST_TIME",
                "SESSION_TTL_MINUTES",
                "MAX_MEMORY_MESSAGES",
                "DAILY_TOKEN_WARNING_THRESHOLD",
            ),
        ),
        (
            "Local Storage & Linux VM Monitor",
            (
                "DB_PATH",
                "GOOGLE_CREDENTIALS_PATH",
                "GOOGLE_TOKEN_PATH",
                "ALLOWED_RESTART_SERVICES",
                "BLOCKED_SERVICES",
            ),
        ),
    ]

    lines = ["# Generated by scripts/setup_wizard.py"]
    emitted: set[str] = set()
    for heading, keys in sections:
        lines.append(f"\n# --- {heading} ---")
        for key in keys:
            if key in values:
                lines.append(f"{key}={_format_env_value(values[key])}")
                emitted.add(key)

    for key, val in values.items():
        if key not in emitted:
            lines.append(f"{key}={_format_env_value(val)}")

    return "\n".join(lines) + "\n"


def write_env_file(env_path: Path, values: dict[str, str]) -> Path | None:
    """Write .env atomically, backing up any existing .env to .env.bak."""
    backup_path: Path | None = None
    if env_path.is_file():
        backup_path = env_path.with_name(f"{env_path.name}.bak")
        backup_path.write_text(env_path.read_text(encoding="utf-8"), encoding="utf-8")
        if os.name == "posix":
            os.chmod(backup_path, 0o600)

    env_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = env_path.with_suffix(".env.tmp")
    tmp_path.write_text(render_env_file(values), encoding="utf-8")
    os.replace(tmp_path, env_path)
    if os.name == "posix":
        os.chmod(env_path, 0o600)
    return backup_path


def render_systemd_unit(
    *,
    linux_user: str,
    app_dir: str,
    venv_subdir: str = ".venv",
    description: str = "Telegram AI Assistant (Gemini + Obsidian + Google Workspace)",
) -> str:
    """Render a hardened systemd unit file for a Linux VM."""
    clean_user = linux_user.strip() or "ubuntu"
    clean_dir = app_dir.strip().rstrip("/") or f"/home/{clean_user}/telegram-ai-assistant"
    python_bin = f"{clean_dir}/{venv_subdir.strip('/')}/bin/python"
    return (
        "[Unit]\n"
        f"Description={description}\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"User={clean_user}\n"
        f"Group={clean_user}\n"
        f"WorkingDirectory={clean_dir}\n"
        f"ExecStart={python_bin} {clean_dir}/main.py\n"
        "Restart=always\n"
        "RestartSec=5\n"
        "Environment=PYTHONUNBUFFERED=1\n"
        "MemoryHigh=220M\n"
        "MemoryMax=300M\n"
        "NoNewPrivileges=true\n"
        "PrivateTmp=true\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


def _prompt_text(
    label: str,
    *,
    default: str = "",
    validator: Callable[[str], object] | None = None,
    allow_empty: bool = False,
) -> str:
    suffix = f" [{default}]" if default else ""
    while True:
        raw = input(f"{label}{suffix}: ").strip()
        value = raw or default
        if not value and not allow_empty:
            print("  Value is required.")
            continue
        if value and validator is not None:
            try:
                validated = validator(value)
                return str(validated)
            except ValueError as exc:
                print(f"  Invalid: {exc}")
                continue
        return value


def _prompt_secret(
    label: str,
    *,
    existing: str = "",
    validator: Callable[[str], object] | None = None,
) -> str:
    hint = " [press Enter to keep existing]" if existing else ""
    while True:
        raw = getpass.getpass(f"{label}{hint}: ").strip()
        value = raw or existing
        if not value:
            print("  Secret value is required.")
            continue
        if validator is not None:
            try:
                validated = validator(value)
                return str(validated)
            except ValueError as exc:
                print(f"  Invalid: {exc}")
                continue
        return value


def _prompt_yes_no(question: str, default: bool = True) -> bool:
    hint = "Y/n" if default else "y/N"
    raw = input(f"{question} [{hint}]: ").strip().lower()
    if not raw:
        return default
    return raw in {"y", "yes", "da"}


def run_wizard(root_dir: Path = ROOT_DIR) -> int:
    """Run the interactive setup wizard to configure .env, OAuth, and systemd."""
    print("=== Telegram-AI-Assistant Interactive Setup Wizard ===")
    print("Secrets are hidden when typed and stored strictly in local .env.\n")

    env_path = root_dir / ".env"
    existing: dict[str, str] = {}
    if env_path.is_file():
        loaded = dotenv_values(env_path)
        existing = {k: v for k, v in loaded.items() if k and v is not None}
        print(f"Detected existing {env_path} (will back up to .env.bak before overwriting).\n")

    # 1. Telegram
    print("[1/5] Telegram Bot (@BotFather + @userinfobot)")
    tg_token = _prompt_secret(
        "  TELEGRAM_BOT_TOKEN",
        existing=existing.get("TELEGRAM_BOT_TOKEN", ""),
        validator=validate_telegram_token,
    )
    if _prompt_yes_no("  Verify Telegram token live via getMe?", default=True):
        ok, info = check_telegram_bot(tg_token)
        status = f"OK ({info})" if ok else f"FAILED ({info})"
        print(f"  Telegram check: {status}")

    allowed_uid = _prompt_text(
        "  ALLOWED_USER_ID (numeric Telegram user ID)",
        default=existing.get("ALLOWED_USER_ID", ""),
        validator=lambda v: validate_positive_int(v, "ALLOWED_USER_ID"),
    )

    # 2. Gemini API
    print("\n[2/5] Google Gemini API (https://aistudio.google.com/apikey)")
    gemini_key = _prompt_secret(
        "  GEMINI_API_KEY",
        existing=existing.get("GEMINI_API_KEY", ""),
    )
    print("  Available model aliases: " + ", ".join(MODEL_CATALOG.keys()))
    default_model = existing.get("GEMINI_MODEL", DEFAULT_MODEL)
    gemini_model = _prompt_text(
        "  GEMINI_MODEL (alias or full ID)",
        default=default_model,
        validator=lambda v: resolve_model_alias(v) or v.strip(),
    )
    fallback_models = _prompt_text(
        "  GEMINI_FALLBACK_MODELS (comma-separated)",
        default=existing.get("GEMINI_FALLBACK_MODELS", ",".join(DEFAULT_FALLBACK_MODELS)),
    )

    # 3. Obsidian GitHub Vault
    print("\n[3/5] Obsidian GitHub Vault Repository")
    github_repo = _prompt_text(
        "  GITHUB_REPO (owner/repo)",
        default=existing.get("GITHUB_REPO", ""),
        validator=validate_github_repo,
    )
    github_branch = _prompt_text(
        "  GITHUB_BRANCH",
        default=existing.get("GITHUB_BRANCH", "main"),
    )
    github_token = _prompt_secret(
        "  GITHUB_TOKEN (fine-grained PAT with Contents Read & Write)",
        existing=existing.get("GITHUB_TOKEN", ""),
    )
    if _prompt_yes_no("  Verify GitHub repository access live?", default=True):
        ok, info = check_github_repo(github_token, github_repo)
        status = f"OK ({info})" if ok else f"WARNING ({info})"
        print(f"  GitHub check: {status}")

    obsidian_folders = _prompt_text(
        "  OBSIDIAN_FOLDERS (comma-separated)",
        default=existing.get("OBSIDIAN_FOLDERS", ",".join(DEFAULT_OBSIDIAN_FOLDERS)),
    )
    quick_tasks_path = _prompt_text(
        "  OBSIDIAN_QUICK_TASKS_PATH",
        default=existing.get("OBSIDIAN_QUICK_TASKS_PATH", DEFAULT_OBSIDIAN_QUICK_TASKS_PATH),
    )

    # 4. Localization & Schedule
    print("\n[4/5] Language, Persona & Schedule")
    bot_language = _prompt_text(
        "  BOT_LANGUAGE ('en' or 'ro')",
        default=existing.get("BOT_LANGUAGE", DEFAULT_BOT_LANGUAGE),
        validator=parse_bot_language,
    )
    owner_name = _prompt_text(
        "  ASSISTANT_OWNER_NAME (optional)",
        default=existing.get("ASSISTANT_OWNER_NAME", ""),
        allow_empty=True,
    )
    timezone_name = _prompt_text(
        "  TIMEZONE (IANA, e.g. UTC or Europe/Bucharest)",
        default=existing.get("TIMEZONE", "UTC"),
        validator=validate_timezone,
    )
    digest_time = _prompt_text(
        "  DAILY_DIGEST_TIME (24h HH:MM)",
        default=existing.get("DAILY_DIGEST_TIME", DEFAULT_DIGEST_TIME),
        validator=validate_hhmm,
    )

    # 5. Server & VM Monitor
    print("\n[5/5] Server & systemd Monitor Settings")
    allowed_services = _prompt_text(
        "  ALLOWED_RESTART_SERVICES",
        default=existing.get("ALLOWED_RESTART_SERVICES", DEFAULT_ALLOWED_RESTART_SERVICES),
        allow_empty=True,
    )
    blocked_services = _prompt_text(
        "  BLOCKED_SERVICES (comma-separated protected services, optional)",
        default=existing.get("BLOCKED_SERVICES", ""),
        allow_empty=True,
    )

    env_values: dict[str, str] = {
        "TELEGRAM_BOT_TOKEN": tg_token,
        "ALLOWED_USER_ID": allowed_uid,
        "GEMINI_API_KEY": gemini_key,
        "GEMINI_MODEL": gemini_model,
        "GEMINI_FALLBACK_MODELS": fallback_models,
        "GEMINI_TIMEOUT_SECONDS": existing.get("GEMINI_TIMEOUT_SECONDS", "45"),
        "GEMINI_RETRY_ATTEMPTS": existing.get("GEMINI_RETRY_ATTEMPTS", "2"),
        "GITHUB_TOKEN": github_token,
        "GITHUB_REPO": github_repo,
        "GITHUB_BRANCH": github_branch,
        "OBSIDIAN_FOLDERS": obsidian_folders,
        "OBSIDIAN_QUICK_TASKS_PATH": quick_tasks_path,
        "BOT_LANGUAGE": bot_language,
        "ASSISTANT_OWNER_NAME": owner_name,
        "TIMEZONE": timezone_name,
        "DAILY_DIGEST_TIME": digest_time,
        "SESSION_TTL_MINUTES": existing.get(
            "SESSION_TTL_MINUTES", str(DEFAULT_SESSION_TTL_MINUTES)
        ),
        "MAX_MEMORY_MESSAGES": existing.get(
            "MAX_MEMORY_MESSAGES", str(DEFAULT_MAX_MEMORY_MESSAGES)
        ),
        "DAILY_TOKEN_WARNING_THRESHOLD": existing.get(
            "DAILY_TOKEN_WARNING_THRESHOLD", str(DEFAULT_DAILY_TOKEN_WARNING_THRESHOLD)
        ),
        "DB_PATH": existing.get("DB_PATH", "data/assistant.db"),
        "GOOGLE_CREDENTIALS_PATH": existing.get(
            "GOOGLE_CREDENTIALS_PATH", "data/credentials.json"
        ),
        "GOOGLE_TOKEN_PATH": existing.get("GOOGLE_TOKEN_PATH", "data/token.json"),
        "ALLOWED_RESTART_SERVICES": allowed_services,
        "BLOCKED_SERVICES": blocked_services,
    }

    backup = write_env_file(env_path, env_values)
    print(f"\nSaved configuration to: {env_path}")
    if backup is not None:
        print(f"Previous .env backed up to: {backup}")

    creds_path = root_dir / env_values["GOOGLE_CREDENTIALS_PATH"]
    if creds_path.is_file():
        if _prompt_yes_no(
            f"\nFound {creds_path}. Run Google Workspace OAuth flow now?", default=False
        ):
            subprocess.run(
                [sys.executable, str(root_dir / "scripts" / "auth_google.py")],
                check=False,
            )
    else:
        print(
            f"\nGoogle Workspace OAuth skipped ({creds_path} not present). "
            "See README.md Step 5 when ready to enable Calendar/Tasks/Gmail/Drive/Sheets."
        )

    if _prompt_yes_no(
        "\nGenerate a local gitignored systemd service unit file under deploy/?", default=False
    ):
        linux_user = _prompt_text("  Linux username on server", default="ubuntu")
        service_name = _prompt_text(
            "  Service filename",
            default=DEFAULT_ALLOWED_RESTART_SERVICES,
            validator=lambda v: v if SERVICE_UNIT_RE.fullmatch(v) else _raise_unit(v),
        )
        if not service_name.endswith(".service"):
            service_name = f"{service_name}.service"
        remote_dir = _prompt_text(
            "  Remote app directory",
            default=f"/home/{linux_user}/telegram-ai-assistant",
        )
        unit_path = root_dir / "deploy" / service_name
        unit_path.write_text(
            render_systemd_unit(linux_user=linux_user, app_dir=remote_dir),
            encoding="utf-8",
        )
        print(f"Generated local systemd unit: {unit_path} (gitignored)")

    print("\nSetup complete! Run locally with:")
    print("  python main.py")
    return 0


def _raise_unit(value: str) -> str:
    raise ValueError(f"Invalid systemd unit name: '{value}'")


def main() -> None:
    raise SystemExit(run_wizard())


if __name__ == "__main__":
    main()

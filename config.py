"""Application configuration and secret-safe helpers."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

DEFAULT_MODEL = "gemini-4-hydrogen"
DEFAULT_FALLBACK_MODELS = ("gemini-3.8-flash", "gemini-3.5-flash-lite")
DEFAULT_GEMINI_TIMEOUT_SECONDS = 45.0
DEFAULT_GEMINI_RETRY_ATTEMPTS = 2
DEFAULT_TIMEZONE = "UTC"
DEFAULT_DIGEST_TIME = "08:00"
DEFAULT_SESSION_TTL_MINUTES = 60
DEFAULT_MAX_MEMORY_MESSAGES = 8
DEFAULT_DAILY_TOKEN_WARNING_THRESHOLD = 250000
MAX_TOOL_TEXT_CHARS = 3800
MAX_DRIVE_BINARY_BYTES = 5 * 1024 * 1024
MAX_WEBPAGE_BYTES = 1 * 1024 * 1024
DEFAULT_DB_PATH = "data/assistant.db"
DEFAULT_GOOGLE_CREDENTIALS_PATH = "data/credentials.json"
DEFAULT_GOOGLE_TOKEN_PATH = "data/token.json"
DEFAULT_ALLOWED_RESTART_SERVICES = "telegram-assistant.service"
DEFAULT_BOT_LANGUAGE = "en"
SUPPORTED_BOT_LANGUAGES = ("en", "ro")
DEFAULT_OBSIDIAN_FOLDERS = ("00_Inbox", "01_Projects", "02_Notes", "03_Resources")
DEFAULT_OBSIDIAN_QUICK_TASKS_PATH = "00_Inbox/Quick_Tasks.md"

DEPRECATED_MODEL_PREFIXES = ("gemini-2.5", "gemini-2.0", "gemini-1.5")

# alias -> (model_id, button_label, description)
MODEL_CATALOG: dict[str, tuple[str, str, str]] = {
    "hydrogen": ("gemini-4-hydrogen", "⚡ Hydrogen", "Fast & balanced (default)"),
    "argon": ("gemini-4-argon", "🔷 Argon", "Efficient reasoning"),
    "neon": ("gemini-4-neon", "🚀 Neon", "Complex tasks, fast"),
    "carbon": ("gemini-4-carbon", "🧠 Carbon", "Strongest reasoning"),
    "flash": ("gemini-3.8-flash", "💨 3.8 Flash", "Fast & capable Flash"),
    "lite": ("gemini-3.5-flash-lite", "🪶 3.5 Flash-Lite", "Ultra-fast / fallback"),
}

MAX_PHOTO_BYTES = 10 * 1024 * 1024
MAX_AUDIO_BYTES = 15 * 1024 * 1024
MAX_PDF_BYTES = 15 * 1024 * 1024


def resolve_model_alias(raw: str) -> str | None:
    """Resolve a user-friendly alias or full model ID into a supported Gemini model ID."""
    cleaned = raw.strip().lower()
    if not cleaned:
        return None
    if cleaned in MODEL_CATALOG:
        return MODEL_CATALOG[cleaned][0]
    for model_id, _, _ in MODEL_CATALOG.values():
        if cleaned == model_id.lower():
            return model_id
    return None


def extract_model_override(text: str) -> tuple[str | None, str]:
    """Detect a leading @<alias> override (e.g. '@neon ...') and return (model_id, rest)."""
    stripped = text.strip()
    match = re.match(r"^@([a-zA-Z0-9._-]+)(?:\s+(.*))?$", stripped, flags=re.DOTALL)
    if not match:
        return None, text
    resolved = resolve_model_alias(match.group(1))
    if resolved is None:
        return None, text
    remainder = (match.group(2) or "").strip()
    return resolved, remainder


def parse_fallback_models(raw: str, primary: str) -> tuple[str, ...]:
    """Parse comma-separated fallback models, upgrading deprecated IDs and deduplicating."""
    seen: list[str] = []
    for item in raw.split(","):
        cleaned = item.strip()
        if not cleaned:
            continue
        if cleaned.startswith(DEPRECATED_MODEL_PREFIXES):
            cleaned = "gemini-3.5-flash-lite"
        if cleaned == primary or cleaned in seen:
            continue
        seen.append(cleaned)
    return tuple(seen)


def parse_digest_time(raw: str) -> tuple[int, int]:
    """Parse an HH:MM 24-hour time string into (hour, minute)."""
    match = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", raw.strip())
    if not match:
        raise ValueError(f"Invalid DAILY_DIGEST_TIME '{raw}'; expected HH:MM (24h).")
    return int(match.group(1)), int(match.group(2))


def parse_bot_language(raw: str) -> str:
    """Validate and normalize BOT_LANGUAGE ('en' or 'ro')."""
    cleaned = (raw or DEFAULT_BOT_LANGUAGE).strip().lower()
    if cleaned not in SUPPORTED_BOT_LANGUAGES:
        supported = ", ".join(SUPPORTED_BOT_LANGUAGES)
        raise ValueError(f"Invalid BOT_LANGUAGE '{raw}'; supported: {supported}.")
    return cleaned


def parse_obsidian_folders(raw: str) -> tuple[str, ...]:
    """Parse comma-separated Obsidian vault folder names."""
    folders: list[str] = []
    for item in raw.split(","):
        cleaned = item.strip().strip("/")
        if not cleaned or "\\" in cleaned or ".." in cleaned or cleaned.startswith(".git"):
            continue
        if cleaned not in folders:
            folders.append(cleaned)
    return tuple(folders) if folders else DEFAULT_OBSIDIAN_FOLDERS


def parse_blocked_services(raw: str) -> frozenset[str]:
    """Parse comma-separated service substrings/names blocked from VM monitor."""
    blocked = {item.strip().lower() for item in raw.split(",") if item.strip()}
    return frozenset(blocked)


def is_blocked_service(service_name: str, blocked_services: Iterable[str]) -> bool:
    """Return True if service_name matches any configured blocked service token."""
    lowered = service_name.strip().lower()
    return any(token in lowered for token in blocked_services if token)


def parse_allowed_services(
    raw: str, blocked_services: Iterable[str] = ()
) -> frozenset[str]:
    """Parse allowed restartable services while excluding blocked services."""
    blocked_list = tuple(b.lower() for b in blocked_services if b)
    services = set()
    for item in raw.split(","):
        cleaned = item.strip()
        if not cleaned:
            continue
        if is_blocked_service(cleaned, blocked_list):
            continue
        services.add(cleaned)
    return frozenset(services)


def sanitize_error(exc: Exception | str, secrets: Iterable[str] = ()) -> str:
    """Redact known secrets and auth tokens from an exception string."""
    text = str(exc) or type(exc).__name__
    for secret in secrets:
        if secret and len(secret) >= 4:
            text = text.replace(secret, "***")
    text = re.sub(r"(?i)(Bearer\s+)[A-Za-z0-9._\-+/=]+", r"\1***", text)
    text = re.sub(r"(?i)([?&](?:key|token|access_token)=)[^&\s]+", r"\1***", text)
    return text[:300]


@dataclass(frozen=True, slots=True)
class Settings:
    """Validated runtime configuration loaded from environment variables."""

    telegram_bot_token: str
    allowed_user_id: int
    gemini_api_key: str
    gemini_model: str
    github_token: str
    github_repo: str
    github_branch: str
    timezone_name: str
    tz: ZoneInfo
    digest_hour: int
    digest_minute: int
    session_ttl_minutes: int
    max_memory_messages: int
    db_path: Path
    allowed_restart_services: frozenset[str]
    gemini_fallback_models: tuple[str, ...] = DEFAULT_FALLBACK_MODELS
    gemini_timeout_seconds: float = DEFAULT_GEMINI_TIMEOUT_SECONDS
    gemini_retry_attempts: int = DEFAULT_GEMINI_RETRY_ATTEMPTS
    google_credentials_path: Path = Path(DEFAULT_GOOGLE_CREDENTIALS_PATH)
    google_token_path: Path = Path(DEFAULT_GOOGLE_TOKEN_PATH)
    daily_token_warning_threshold: int = DEFAULT_DAILY_TOKEN_WARNING_THRESHOLD
    bot_language: str = DEFAULT_BOT_LANGUAGE
    assistant_owner_name: str = ""
    obsidian_folders: tuple[str, ...] = DEFAULT_OBSIDIAN_FOLDERS
    obsidian_quick_tasks_path: str = DEFAULT_OBSIDIAN_QUICK_TASKS_PATH
    blocked_services: frozenset[str] = frozenset()
    max_photo_bytes: int = MAX_PHOTO_BYTES
    max_audio_bytes: int = MAX_AUDIO_BYTES
    max_pdf_bytes: int = MAX_PDF_BYTES
    max_tool_hops: int = 6
    confirmation_ttl_seconds: int = 300

    @property
    def secret_values(self) -> tuple[str, ...]:
        return (self.telegram_bot_token, self.gemini_api_key, self.github_token)


def _require_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError(f"Missing required environment variable: {name}")
    return value


def load_settings(env_path: str | Path | None = None) -> Settings:
    """Load and validate application settings from environment / .env file."""
    if env_path is not None:
        load_dotenv(dotenv_path=env_path, override=False)
    else:
        load_dotenv(override=False)

    telegram_bot_token = _require_env("TELEGRAM_BOT_TOKEN")
    raw_user_id = _require_env("ALLOWED_USER_ID")
    try:
        allowed_user_id = int(raw_user_id)
    except ValueError as exc:
        raise ValueError("ALLOWED_USER_ID must be a valid integer.") from exc
    if allowed_user_id <= 0:
        raise ValueError("ALLOWED_USER_ID must be a positive integer.")

    gemini_api_key = _require_env("GEMINI_API_KEY")
    gemini_model = os.getenv("GEMINI_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    if gemini_model.startswith(DEPRECATED_MODEL_PREFIXES):
        gemini_model = DEFAULT_MODEL

    fallback_raw = os.getenv(
        "GEMINI_FALLBACK_MODELS", ",".join(DEFAULT_FALLBACK_MODELS)
    )
    gemini_fallback_models = parse_fallback_models(fallback_raw, primary=gemini_model)
    gemini_timeout_seconds = max(
        5.0,
        float(os.getenv("GEMINI_TIMEOUT_SECONDS", str(DEFAULT_GEMINI_TIMEOUT_SECONDS))),
    )
    gemini_retry_attempts = max(
        1,
        min(
            3,
            int(os.getenv("GEMINI_RETRY_ATTEMPTS", str(DEFAULT_GEMINI_RETRY_ATTEMPTS))),
        ),
    )

    github_token = _require_env("GITHUB_TOKEN")
    github_repo = _require_env("GITHUB_REPO")
    if "/" not in github_repo:
        raise ValueError("GITHUB_REPO must be in 'owner/repo' format.")
    github_branch = os.getenv("GITHUB_BRANCH", "main").strip() or "main"

    timezone_name = os.getenv("TIMEZONE", DEFAULT_TIMEZONE).strip() or DEFAULT_TIMEZONE
    tz = ZoneInfo(timezone_name)

    digest_raw = os.getenv("DAILY_DIGEST_TIME", DEFAULT_DIGEST_TIME).strip() or DEFAULT_DIGEST_TIME
    digest_hour, digest_minute = parse_digest_time(digest_raw)

    bot_language = parse_bot_language(os.getenv("BOT_LANGUAGE", DEFAULT_BOT_LANGUAGE))
    assistant_owner_name = os.getenv("ASSISTANT_OWNER_NAME", "").strip()[:60]
    obsidian_folders = parse_obsidian_folders(
        os.getenv("OBSIDIAN_FOLDERS", ",".join(DEFAULT_OBSIDIAN_FOLDERS))
    )
    quick_tasks_raw = (
        os.getenv("OBSIDIAN_QUICK_TASKS_PATH", DEFAULT_OBSIDIAN_QUICK_TASKS_PATH).strip()
        or DEFAULT_OBSIDIAN_QUICK_TASKS_PATH
    )
    if (
        quick_tasks_raw.startswith("/")
        or "\\" in quick_tasks_raw
        or ".." in quick_tasks_raw.split("/")
    ):
        raise ValueError("OBSIDIAN_QUICK_TASKS_PATH must be a safe relative vault path.")

    session_ttl_minutes = max(
        5, int(os.getenv("SESSION_TTL_MINUTES", str(DEFAULT_SESSION_TTL_MINUTES)))
    )
    max_memory_messages = max(
        2, int(os.getenv("MAX_MEMORY_MESSAGES", str(DEFAULT_MAX_MEMORY_MESSAGES)))
    )
    db_path = Path(os.getenv("DB_PATH", DEFAULT_DB_PATH).strip() or DEFAULT_DB_PATH)
    google_credentials_path = Path(
        os.getenv("GOOGLE_CREDENTIALS_PATH", DEFAULT_GOOGLE_CREDENTIALS_PATH).strip()
        or DEFAULT_GOOGLE_CREDENTIALS_PATH
    )
    google_token_path = Path(
        os.getenv("GOOGLE_TOKEN_PATH", DEFAULT_GOOGLE_TOKEN_PATH).strip()
        or DEFAULT_GOOGLE_TOKEN_PATH
    )
    blocked_services = parse_blocked_services(os.getenv("BLOCKED_SERVICES", ""))
    allowed_restart_services = parse_allowed_services(
        os.getenv("ALLOWED_RESTART_SERVICES", DEFAULT_ALLOWED_RESTART_SERVICES),
        blocked_services=blocked_services,
    )
    daily_token_warning_threshold = max(
        1000,
        int(
            os.getenv(
                "DAILY_TOKEN_WARNING_THRESHOLD",
                str(DEFAULT_DAILY_TOKEN_WARNING_THRESHOLD),
            )
        ),
    )

    return Settings(
        telegram_bot_token=telegram_bot_token,
        allowed_user_id=allowed_user_id,
        gemini_api_key=gemini_api_key,
        gemini_model=gemini_model,
        github_token=github_token,
        github_repo=github_repo,
        github_branch=github_branch,
        timezone_name=timezone_name,
        tz=tz,
        digest_hour=digest_hour,
        digest_minute=digest_minute,
        session_ttl_minutes=session_ttl_minutes,
        max_memory_messages=max_memory_messages,
        db_path=db_path,
        allowed_restart_services=allowed_restart_services,
        gemini_fallback_models=gemini_fallback_models,
        gemini_timeout_seconds=gemini_timeout_seconds,
        gemini_retry_attempts=gemini_retry_attempts,
        google_credentials_path=google_credentials_path,
        google_token_path=google_token_path,
        daily_token_warning_threshold=daily_token_warning_threshold,
        bot_language=bot_language,
        assistant_owner_name=assistant_owner_name,
        obsidian_folders=obsidian_folders,
        obsidian_quick_tasks_path=quick_tasks_raw,
        blocked_services=blocked_services,
    )

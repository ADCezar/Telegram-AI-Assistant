"""Obsidian vault tools via GitHub REST API and SSRF-safe webpage preview."""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import re
import socket
from datetime import datetime
from typing import Any
from urllib.parse import quote, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from config import (
    DEFAULT_OBSIDIAN_FOLDERS,
    DEFAULT_OBSIDIAN_QUICK_TASKS_PATH,
    MAX_TOOL_TEXT_CHARS,
    MAX_WEBPAGE_BYTES,
    Settings,
)
from core.i18n import t
from core.registry import RiskTier, ToolContext, ToolRegistry, ToolSpec

QUICK_TASKS_PATH = DEFAULT_OBSIDIAN_QUICK_TASKS_PATH
ALLOWED_FOLDERS = DEFAULT_OBSIDIAN_FOLDERS
FORBIDDEN_PATH_PARTS = {".", "..", ".git", ".obsidian"}
BLOCKED_HOSTNAMES = {"localhost", "metadata.google.internal"}


class InvalidVaultPathError(ValueError):
    """Raised when an Obsidian vault path fails traversal/safety checks."""


def validate_vault_path(path: str) -> str:
    """Normalize and validate a relative Obsidian vault path."""
    cleaned = path.strip()
    if not cleaned or "\\" in cleaned or cleaned.startswith("/"):
        raise InvalidVaultPathError(f"Invalid vault path: '{path}'")
    if any(ord(ch) < 32 for ch in cleaned):
        raise InvalidVaultPathError("Path contains control characters.")

    parts = [part for part in cleaned.split("/") if part != ""]
    if not parts:
        raise InvalidVaultPathError("Empty vault path.")
    for part in parts:
        if part in FORBIDDEN_PATH_PARTS or part.startswith(".git"):
            raise InvalidVaultPathError(f"Forbidden path segment: '{part}'")
    return "/".join(parts)


def sanitize_slug(slug: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", slug.lower().strip()).strip("-")
    return cleaned[:50] or "note"


def _is_unsafe_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    )


async def is_safe_public_url(url: str) -> bool:
    """Validate that a URL uses http(s) and does not point to private/internal hosts."""
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False

    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False

    host = parsed.hostname.lower().rstrip(".")
    if host in BLOCKED_HOSTNAMES or host.endswith((".local", ".internal")):
        return False

    try:
        ip_obj = ipaddress.ip_address(host)
        return not _is_unsafe_ip(ip_obj)
    except ValueError:
        pass

    try:
        loop = asyncio.get_running_loop()
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        infos = await loop.getaddrinfo(host, port)
    except (socket.gaierror, OSError):
        return False

    for info in infos:
        addr = info[4][0].split("%")[0]
        try:
            if _is_unsafe_ip(ipaddress.ip_address(addr)):
                return False
        except ValueError:
            return False
    return True


def _github_headers(settings: Settings) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {settings.github_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _contents_url(settings: Settings, path: str) -> str:
    safe_path = quote(validate_vault_path(path), safe="/")
    return f"https://api.github.com/repos/{settings.github_repo}/contents/{safe_path}"


async def github_get_file(
    client: httpx.AsyncClient, settings: Settings, path: str
) -> tuple[str | None, str | None]:
    """Fetch UTF-8 file content and SHA from GitHub, or (None, None) if missing."""
    url = f"{_contents_url(settings, path)}?ref={quote(settings.github_branch, safe='')}"
    resp = await client.get(url, headers=_github_headers(settings), timeout=15.0)
    if resp.status_code == 404:
        return None, None
    resp.raise_for_status()
    payload = resp.json()
    raw_content = base64.b64decode(payload["content"]).decode("utf-8")
    return raw_content, payload["sha"]


async def github_put_file(
    client: httpx.AsyncClient,
    settings: Settings,
    path: str,
    content_bytes: bytes,
    commit_msg: str,
    sha: str | None = None,
) -> str:
    """Create or update a file in the GitHub repository."""
    body: dict[str, Any] = {
        "message": commit_msg[:120],
        "content": base64.b64encode(content_bytes).decode("ascii"),
        "branch": settings.github_branch,
    }
    if sha:
        body["sha"] = sha
    resp = await client.put(
        _contents_url(settings, path),
        headers=_github_headers(settings),
        json=body,
        timeout=20.0,
    )
    resp.raise_for_status()
    return resp.json()["content"]["html_url"]


async def github_delete_file(
    client: httpx.AsyncClient,
    settings: Settings,
    path: str,
    commit_msg: str,
    sha: str,
) -> None:
    """Delete a file from the GitHub repository."""
    body = {
        "message": commit_msg[:120],
        "sha": sha,
        "branch": settings.github_branch,
    }
    resp = await client.request(
        "DELETE",
        _contents_url(settings, path),
        headers=_github_headers(settings),
        json=body,
        timeout=20.0,
    )
    resp.raise_for_status()


async def github_list_tree(client: httpx.AsyncClient, settings: Settings) -> list[str]:
    """List blob paths in the Obsidian repository using the Git Trees API."""
    branch = quote(settings.github_branch, safe="")
    url = f"https://api.github.com/repos/{settings.github_repo}/git/trees/{branch}?recursive=1"
    resp = await client.get(url, headers=_github_headers(settings), timeout=20.0)
    resp.raise_for_status()
    tree = resp.json().get("tree", [])
    return [
        entry["path"]
        for entry in tree
        if entry.get("type") == "blob" and not entry.get("path", "").startswith(".")
    ]


def build_markdown(
    title: str,
    markdown_body: str,
    tags: list[str],
    now: datetime,
    source: str = "telegram-assistant",
    attachment_embed: str | None = None,
) -> str:
    """Format an Obsidian Markdown document with YAML frontmatter."""
    safe_title = title.strip().replace('"', "'") or "Quick Note"
    clean_tags = [re.sub(r"[^a-zA-Z0-9_-]", "", t_item.lower()) for t_item in tags if t_item]
    clean_tags = [t_item for t_item in clean_tags if t_item][:5]
    if "inbox" not in clean_tags:
        clean_tags.insert(0, "inbox")
    tags_yaml = ", ".join(clean_tags)

    parts = [
        "---",
        f'title: "{safe_title}"',
        f"created: {now.strftime('%Y-%m-%d %H:%M')}",
        f"source: {source}",
        f"tags: [{tags_yaml}]",
        "---",
        "",
        f"# {safe_title}",
        "",
    ]
    if attachment_embed:
        parts.extend([f"![[{attachment_embed}]]", ""])
    parts.append(markdown_body.strip())
    parts.append("")
    return "\n".join(parts)


# ----------------------------------------------------------------------
# Tool handlers
# ----------------------------------------------------------------------


async def _handle_save_note(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    title = str(args.get("title", "Quick Note")).strip() or "Quick Note"
    markdown_body = str(args.get("markdown_body", "")).strip()
    if not markdown_body:
        return {"ok": False, "error": "markdown_body cannot be empty."}

    allowed_folders = ctx.settings.obsidian_folders or DEFAULT_OBSIDIAN_FOLDERS
    default_folder = allowed_folders[0]
    folder = str(args.get("folder", default_folder)).strip() or default_folder
    if folder not in allowed_folders:
        folder = validate_vault_path(folder)

    slug = sanitize_slug(str(args.get("slug") or title))
    tags = [str(tag) for tag in (args.get("tags") or [])]
    now = datetime.now(ctx.settings.tz)
    timestamp = now.strftime("%Y-%m-%d_%H%M")

    custom_path = args.get("path")
    if custom_path:
        md_path = validate_vault_path(str(custom_path))
        if not md_path.endswith(".md"):
            md_path = f"{md_path}.md"
        _, existing_sha = await github_get_file(ctx.http_client, ctx.settings, md_path)
        if existing_sha is not None:
            return {
                "ok": False,
                "error": (
                    f"File already exists: {md_path}. Use append_to_obsidian_note instead."
                ),
            }
    else:
        md_path = f"{folder}/{timestamp}_{slug}.md"

    attachment_embed: str | None = None
    attachment_path: str | None = None
    att_ref = args.get("attachment_ref")
    if att_ref:
        att = ctx.media.get(str(att_ref))
        if att is None:
            return {"ok": False, "error": f"Attachment '{att_ref}' not found in current turn."}
        safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", att.filename).strip("_") or "file"
        att_filename = f"{timestamp}_{safe_name}"
        attachment_path = f"{default_folder}/attachments/{att_filename}"
        await github_put_file(
            ctx.http_client,
            ctx.settings,
            path=attachment_path,
            content_bytes=att.data,
            commit_msg=f"inbox(attachment): {att_filename}",
        )
        attachment_embed = att_filename

    md_content = build_markdown(
        title=title,
        markdown_body=markdown_body,
        tags=tags,
        now=now,
        attachment_embed=attachment_embed,
    )
    try:
        html_url = await github_put_file(
            ctx.http_client,
            ctx.settings,
            path=md_path,
            content_bytes=md_content.encode("utf-8"),
            commit_msg=f"note: {title[:60]}",
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 422:
            return {
                "ok": False,
                "error": (
                    f"File already exists: {md_path}. Use append_to_obsidian_note instead."
                ),
            }
        raise

    return {
        "ok": True,
        "path": md_path,
        "attachment_path": attachment_path,
        "url": html_url,
    }


async def _handle_append_note(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    path = validate_vault_path(str(args.get("path", "")))
    content_to_append = str(args.get("content", "")).strip()
    if not content_to_append:
        return {"ok": False, "error": "content cannot be empty."}

    existing, sha = await github_get_file(ctx.http_client, ctx.settings, path)
    if existing is None or sha is None:
        return {"ok": False, "error": f"File not found: {path}"}

    sep = "\n" if existing.endswith("\n") else "\n\n"
    updated = f"{existing}{sep}{content_to_append}\n"
    url = await github_put_file(
        ctx.http_client,
        ctx.settings,
        path=path,
        content_bytes=updated.encode("utf-8"),
        commit_msg=f"append: {path}",
        sha=sha,
    )
    return {"ok": True, "path": path, "url": url}


async def _handle_read_note(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    path = validate_vault_path(str(args.get("path", "")))
    content, _ = await github_get_file(ctx.http_client, ctx.settings, path)
    if content is None:
        return {"ok": False, "error": f"File not found: {path}"}
    truncated = len(content) > MAX_TOOL_TEXT_CHARS
    return {
        "ok": True,
        "path": path,
        "content": content[:MAX_TOOL_TEXT_CHARS],
        "truncated": truncated,
    }


async def _handle_search_vault(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    query = str(args.get("query", "")).strip()
    folder_prefix = str(args.get("folder_prefix", "")).strip()
    limit = min(20, max(1, int(args.get("limit", 10))))

    paths = await github_list_tree(ctx.http_client, ctx.settings)
    prefix: str | None = None
    if folder_prefix:
        prefix = validate_vault_path(folder_prefix)
        paths = [p for p in paths if p.startswith(prefix)]

    if not query:
        return {"ok": True, "matches": paths[:limit], "total": len(paths)}

    q_lower = query.lower()
    path_matches = [p for p in paths if q_lower in p.lower()][:limit]

    content_matches: list[str] = []
    try:
        search_q = quote(f"{query} repo:{ctx.settings.github_repo}", safe="")
        url = f"https://api.github.com/search/code?q={search_q}&per_page={limit}"
        resp = await ctx.http_client.get(url, headers=_github_headers(ctx.settings), timeout=10.0)
        if resp.status_code == 200:
            items = resp.json().get("items", [])
            content_matches = [
                item["path"]
                for item in items
                if "path" in item and (prefix is None or item["path"].startswith(prefix))
            ]
    except Exception:
        content_matches = []

    merged = list(dict.fromkeys([*path_matches, *content_matches]))[:limit]
    return {"ok": True, "query": query, "matches": merged}


async def _handle_manage_quick_tasks(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    action = str(args.get("action", "list")).strip().lower()
    task_text = str(args.get("task_text", "")).strip()
    quick_tasks_path = ctx.settings.obsidian_quick_tasks_path or QUICK_TASKS_PATH

    existing, sha = await github_get_file(ctx.http_client, ctx.settings, quick_tasks_path)
    if existing is None:
        existing = "---\ntitle: Quick Tasks\ntags: [inbox, tasks]\n---\n\n# Quick Tasks\n\n"
        sha = None

    if action == "list":
        open_tasks: list[str] = []
        done_count = 0
        for line in existing.splitlines():
            stripped = line.strip()
            if stripped.startswith("- [ ] "):
                open_tasks.append(stripped[6:])
            elif stripped.lower().startswith("- [x] "):
                done_count += 1
        return {"ok": True, "open_tasks": open_tasks, "done_count": done_count}

    if action == "add":
        if not task_text:
            return {"ok": False, "error": "task_text is required for action='add'."}
        now_str = datetime.now(ctx.settings.tz).strftime("%Y-%m-%d %H:%M")
        sep = "" if existing.endswith("\n") else "\n"
        updated = f"{existing}{sep}- [ ] {task_text} *(added {now_str})*\n"
        await github_put_file(
            ctx.http_client,
            ctx.settings,
            path=quick_tasks_path,
            content_bytes=updated.encode("utf-8"),
            commit_msg=f"inbox(task): {task_text[:50]}",
            sha=sha,
        )
        return {"ok": True, "action": "add", "task": task_text}

    if action == "complete":
        if not task_text:
            return {"ok": False, "error": "task_text is required for action='complete'."}
        needle = task_text.lower()
        lines = existing.splitlines(keepends=True)
        matched_line: str | None = None
        new_lines: list[str] = []
        for line in lines:
            if matched_line is None and line.lstrip().startswith("- [ ] "):
                if needle in line.lower():
                    matched_line = line.strip()
                    new_lines.append(line.replace("- [ ] ", "- [x] ", 1))
                    continue
            new_lines.append(line)

        if matched_line is None:
            return {"ok": False, "error": f"No open task matching '{task_text}'."}

        await github_put_file(
            ctx.http_client,
            ctx.settings,
            path=quick_tasks_path,
            content_bytes="".join(new_lines).encode("utf-8"),
            commit_msg=f"inbox(task-done): {task_text[:50]}",
            sha=sha,
        )
        return {"ok": True, "action": "complete", "completed": matched_line}

    return {"ok": False, "error": f"Unsupported action '{action}'."}


async def _handle_fetch_webpage(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    url = str(args.get("url", "")).strip()
    if not await is_safe_public_url(url):
        return {"ok": False, "error": "URL rejected by safety policy (must be public http/https)."}

    current_url = url
    headers = {"User-Agent": "Mozilla/5.0 (compatible; TelegramAIAssistant/3.0)"}

    for _ in range(4):
        async with ctx.http_client.stream(
            "GET",
            current_url,
            headers=headers,
            follow_redirects=False,
            timeout=10.0,
        ) as resp:
            if resp.status_code in {301, 302, 303, 307, 308} and resp.headers.get("location"):
                next_url = urljoin(current_url, resp.headers["location"])
                if not await is_safe_public_url(next_url):
                    return {"ok": False, "error": "Redirect target rejected by safety policy."}
                current_url = next_url
                continue

            resp.raise_for_status()
            content_type = resp.headers.get("content-type", "")
            if "text/html" not in content_type and "text/plain" not in content_type:
                return {
                    "ok": True,
                    "url": current_url,
                    "title": "",
                    "text": f"(non-HTML: {content_type})",
                }

            buf = bytearray()
            async for chunk in resp.aiter_bytes():
                remaining = MAX_WEBPAGE_BYTES - len(buf)
                if remaining <= 0:
                    break
                buf.extend(chunk[:remaining])
                if len(buf) >= MAX_WEBPAGE_BYTES:
                    break

            encoding = resp.encoding or "utf-8"
            html_text = bytes(buf).decode(encoding, errors="replace")
            soup = BeautifulSoup(html_text, "html.parser")
            for tag in soup(["script", "style", "noscript", "nav", "footer"]):
                tag.decompose()
            title = soup.title.string.strip() if soup.title and soup.title.string else ""
            text = re.sub(r"\s+", " ", soup.get_text(" ")).strip()[:MAX_TOOL_TEXT_CHARS]
            return {"ok": True, "url": current_url, "title": title, "text": text}

    return {"ok": False, "error": "Too many redirects."}


async def _handle_delete_note(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    path = validate_vault_path(str(args.get("path", "")))
    _, sha = await github_get_file(ctx.http_client, ctx.settings, path)
    if sha is None:
        return {"ok": False, "error": f"File not found: {path}"}
    await github_delete_file(
        ctx.http_client,
        ctx.settings,
        path=path,
        commit_msg=f"delete: {path}",
        sha=sha,
    )
    return {"ok": True, "message": t(ctx.settings.bot_language, "obsidian_deleted", path=path)}


def register_obsidian_tools(
    registry: ToolRegistry, settings: Settings | None = None
) -> None:
    """Register Obsidian GitHub vault and webpage preview tools."""
    folders = list(
        settings.obsidian_folders if settings is not None else DEFAULT_OBSIDIAN_FOLDERS
    )
    quick_tasks_path = (
        settings.obsidian_quick_tasks_path
        if settings is not None
        else DEFAULT_OBSIDIAN_QUICK_TASKS_PATH
    )
    lang = settings.bot_language if settings is not None else "en"

    def _describe_delete(args: dict[str, Any]) -> str:
        path = str(args.get("path", "")).strip()
        return t(lang, "obsidian_delete_confirm", path=path)

    registry.register(
        ToolSpec(
            name="save_obsidian_note",
            description="Save a Markdown note (+ optional staged attachment_ref) in Obsidian.",
            parameters={
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Title."},
                    "markdown_body": {"type": "string", "description": "Markdown body."},
                    "folder": {
                        "type": "string",
                        "enum": folders,
                        "description": "Target folder.",
                    },
                    "slug": {"type": "string", "description": "ASCII slug."},
                    "tags": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Tags without #.",
                    },
                    "path": {"type": "string", "description": "Optional relative .md path."},
                    "attachment_ref": {"type": "string", "description": "Turn attachment ID."},
                },
                "required": ["title", "markdown_body"],
            },
            risk_tier=RiskTier.SAFE_WRITE,
            handler=_handle_save_note,
        )
    )

    registry.register(
        ToolSpec(
            name="append_to_obsidian_note",
            description="Append Markdown text to an existing Obsidian note.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative .md path."},
                    "content": {"type": "string", "description": "Markdown to append."},
                },
                "required": ["path", "content"],
            },
            risk_tier=RiskTier.SAFE_WRITE,
            handler=_handle_append_note,
        )
    )

    registry.register(
        ToolSpec(
            name="read_obsidian_note",
            description="Read an Obsidian note by relative path (truncated to 3800 chars).",
            parameters={
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Relative path."}},
                "required": ["path"],
            },
            risk_tier=RiskTier.READ,
            handler=_handle_read_note,
        )
    )

    registry.register(
        ToolSpec(
            name="search_obsidian_vault",
            description="Search Obsidian file paths and Markdown contents by keyword.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Keyword or filename."},
                    "folder_prefix": {"type": "string", "description": "Optional folder."},
                    "limit": {"type": "integer", "description": "Max results."},
                },
                "required": ["query"],
            },
            risk_tier=RiskTier.READ,
            handler=_handle_search_vault,
        )
    )

    registry.register(
        ToolSpec(
            name="manage_quick_tasks",
            description=f"List, add, or complete tasks in {quick_tasks_path}.",
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["list", "add", "complete"],
                        "description": "Operation.",
                    },
                    "task_text": {"type": "string", "description": "Task text or match."},
                },
                "required": ["action"],
            },
            risk_tier=RiskTier.SAFE_WRITE,
            handler=_handle_manage_quick_tasks,
        )
    )

    registry.register(
        ToolSpec(
            name="fetch_webpage_preview",
            description="Fetch clean readable text from a public URL.",
            parameters={
                "type": "object",
                "properties": {"url": {"type": "string", "description": "Public URL."}},
                "required": ["url"],
            },
            risk_tier=RiskTier.READ,
            handler=_handle_fetch_webpage,
        )
    )

    registry.register(
        ToolSpec(
            name="delete_obsidian_note",
            description="Delete an Obsidian file (button confirmation required).",
            parameters={
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Relative path."}},
                "required": ["path"],
            },
            risk_tier=RiskTier.CONFIRMED,
            handler=_handle_delete_note,
            describe_confirmation=_describe_delete,
        )
    )

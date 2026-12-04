"""Turn-scoped multimodal attachment extraction and memory-safe staging."""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from typing import Literal

from telegram import Message

from config import Settings
from core.i18n import t

MediaKind = Literal["image", "audio", "document"]


class MediaTooLargeError(ValueError):
    """Raised when a Telegram attachment exceeds configured memory limits."""


@dataclass(slots=True)
class StagedAttachment:
    """In-memory attachment staged only for the duration of a single turn."""

    ref_id: str
    kind: MediaKind
    filename: str
    mime_type: str
    data: bytes


@dataclass(slots=True)
class TurnMediaContext:
    """Collection of attachments available to the agent and tools during one turn."""

    attachments: dict[str, StagedAttachment] = field(default_factory=dict)

    def add(
        self,
        kind: MediaKind,
        filename: str,
        mime_type: str,
        data: bytes,
    ) -> StagedAttachment:
        ref_id = f"turn_attachment_{len(self.attachments) + 1}"
        item = StagedAttachment(
            ref_id=ref_id,
            kind=kind,
            filename=filename,
            mime_type=mime_type,
            data=data,
        )
        self.attachments[ref_id] = item
        return item

    def get(self, ref_id: str) -> StagedAttachment | None:
        return self.attachments.get(ref_id)

    def to_gemini_blocks(self) -> list[dict[str, str]]:
        blocks: list[dict[str, str]] = []
        for item in self.attachments.values():
            blocks.append(
                {
                    "type": item.kind,
                    "data": base64.b64encode(item.data).decode("ascii"),
                    "mime_type": item.mime_type,
                }
            )
        return blocks

    def describe_for_prompt(self) -> str:
        if not self.attachments:
            return ""
        lines = ["Attached media in this turn (reference IDs available for Obsidian saving):"]
        for item in self.attachments.values():
            size_kb = max(1, len(item.data) // 1024)
            lines.append(
                f"- {item.ref_id}: kind={item.kind}, filename={item.filename}, "
                f"mime={item.mime_type}, size={size_kb}KB"
            )
        return "\n".join(lines)

    def clear(self) -> None:
        """Release byte buffers immediately after turn completion."""
        self.attachments.clear()


async def _download_with_cap(
    tg_obj, max_bytes: int, label: str, lang: str = "en"
) -> bytes:
    declared_size = getattr(tg_obj, "file_size", None)
    if declared_size is not None and declared_size > max_bytes:
        limit_mb = max_bytes // (1024 * 1024)
        raise MediaTooLargeError(t(lang, "media_too_large", label=label, limit_mb=limit_mb))
    tg_file = await tg_obj.get_file()
    raw = bytes(await tg_file.download_as_bytearray())
    if len(raw) > max_bytes:
        limit_mb = max_bytes // (1024 * 1024)
        raise MediaTooLargeError(t(lang, "media_too_large", label=label, limit_mb=limit_mb))
    return raw


async def extract_telegram_media(message: Message, settings: Settings) -> TurnMediaContext:
    """Download supported Telegram media (voice, audio, photo, PDF) within RAM caps."""
    ctx = TurnMediaContext()
    lang = settings.bot_language

    if message.voice:
        data = await _download_with_cap(
            message.voice, settings.max_audio_bytes, "voice", lang=lang
        )
        mime = message.voice.mime_type or "audio/ogg"
        ctx.add(kind="audio", filename="voice.ogg", mime_type=mime, data=data)

    elif message.audio:
        data = await _download_with_cap(
            message.audio, settings.max_audio_bytes, "audio", lang=lang
        )
        mime = message.audio.mime_type or "audio/mpeg"
        filename = message.audio.file_name or "audio.mp3"
        ctx.add(kind="audio", filename=filename, mime_type=mime, data=data)

    elif message.photo:
        largest = message.photo[-1]
        data = await _download_with_cap(
            largest, settings.max_photo_bytes, "photo", lang=lang
        )
        ctx.add(kind="image", filename="photo.jpg", mime_type="image/jpeg", data=data)

    elif message.document:
        doc = message.document
        mime = (doc.mime_type or "").lower()
        name = doc.file_name or "document.pdf"
        if mime == "application/pdf" or name.lower().endswith(".pdf"):
            data = await _download_with_cap(
                doc, settings.max_pdf_bytes, "PDF", lang=lang
            )
            ctx.add(
                kind="document",
                filename=name,
                mime_type="application/pdf",
                data=data,
            )

    return ctx

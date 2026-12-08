from __future__ import annotations

import html
import logging
import re
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message

from bot.constants import (
    INSTAGRAM_RE,
    PINTEREST_RE,
    TELEGRAM_STORY_RE,
    TIKTOK_RE,
    URL_RE,
    YOUTUBE_RE,
)

logger = logging.getLogger(__name__)


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def esc(value: object) -> str:
    if value is None:
        return ""
    return html.escape(str(value), quote=False)


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return "0:00"
    try:
        total = int(float(seconds))
    except (TypeError, ValueError):
        return "0:00"
    if total < 0:
        return "0:00"
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def human_size(size: float | None) -> str:
    if not size or size < 0:
        return "0 B"
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


def extract_url(text: str | None) -> str | None:
    if not text:
        return None
    match = URL_RE.search(text)
    if not match:
        return None
    url = match.group(0).rstrip(".,;:!?»)\"'")
    while url.endswith(")") and url.count("(") < url.count(")"):
        url = url[:-1]
    while url.endswith("]") and url.count("[") < url.count("]"):
        url = url[:-1]
    return url


def detect_platform(url: str) -> str | None:
    if YOUTUBE_RE.match(url):
        return "youtube"
    if INSTAGRAM_RE.match(url):
        return "instagram"
    if TIKTOK_RE.match(url):
        return "tiktok"
    if PINTEREST_RE.match(url):
        return "pinterest"
    if TELEGRAM_STORY_RE.match(url):
        return "telegram"
    return None


def truncate_escaped(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[: max(0, limit - 1)]
    amp = cut.rfind("&")
    if amp != -1 and ";" not in cut[amp:]:
        cut = cut[:amp]
    return cut.rstrip() + "…"


def make_caption(
    title: str | None = None,
    signature: str | None = None,
    extra: str | None = None,
) -> str | None:
    parts = [esc(part) for part in (title, extra) if part]
    body = "\n".join(parts)
    sig = esc(signature) if signature else ""
    if not body and not sig:
        return None
    if sig:
        available = 1024 - len(sig) - 2
        if available <= 0:
            return truncate_escaped(sig, 1024)
        if len(body) > available:
            body = truncate_escaped(body, available)
        return f"{body}\n\n{sig}" if body else sig
    return truncate_escaped(body, 1024)


def split_lines(items: Sequence[str], max_length: int = 3900) -> Iterable[str]:
    chunk: list[str] = []
    size = 0
    for item in items:
        added = len(item) + 1
        if chunk and size + added > max_length:
            yield "\n".join(chunk)
            chunk = []
            size = 0
        chunk.append(item)
        size += added
    if chunk:
        yield "\n".join(chunk)


def parse_button_lines(text: str) -> list[tuple[str, str]]:
    buttons: list[tuple[str, str]] = []
    pattern = re.compile(r"^(.+?)\s*[-–—]\s*(https?://\S+)\s*$")
    for number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        match = pattern.match(line)
        if not match:
            raise ValueError(
                f"{number}-qator noto'g'ri. Format: Tugma matni - https://t.me/kanal"
            )
        label, url = match.group(1).strip(), match.group(2).strip()
        if not label:
            raise ValueError(f"{number}-qatorda tugma matni bo'sh.")
        if len(label) > 64:
            raise ValueError(f"{number}-qatordagi tugma matni 64 belgidan oshmasligi kerak.")
        if len(url) > 2048:
            raise ValueError(f"{number}-qatordagi havola juda uzun.")
        buttons.append((label, url))
    if not buttons:
        raise ValueError("Kamida bitta tugma yuboring.")
    if len(buttons) > 20:
        raise ValueError("Ko'pi bilan 20 ta tugma qo'shish mumkin.")
    return buttons


async def safe_delete(message: Message | None) -> None:
    if message is None:
        return
    try:
        await message.delete()
    except TelegramBadRequest:
        logger.debug("Message delete skipped: already gone or not editable")
    except Exception as exc:
        logger.debug("Message delete failed: %s", exc)


async def safe_edit_text(message: Message | None, text: str, reply_markup=None) -> None:
    if message is None:
        return
    try:
        await message.edit_text(text, reply_markup=reply_markup, parse_mode="HTML")
    except TelegramBadRequest:
        logger.debug("Message edit skipped: not changed or not editable")
    except Exception as exc:
        logger.debug("Message edit failed: %s", exc)

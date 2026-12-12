from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from bot.services import shazam as shazam_service

logger = logging.getLogger(__name__)


def acrcloud_configured() -> bool:
    return bool(
        (os.getenv("ACR_HOST") or "").strip()
        and (os.getenv("ACR_ACCESS_KEY") or "").strip()
        and (os.getenv("ACR_ACCESS_SECRET") or "").strip()
    )


def recognition_provider_name() -> str:
    return "ACRCloud" if acrcloud_configured() else "Shazamio"


async def recognize_audio_file(source: Path, workdir: str) -> dict[str, Any] | None:
    try:
        return await shazam_service.recognize_file(source, workdir)
    except Exception as exc:
        logger.warning("Audio recognition failed: %s", exc)
        return None


async def recognize_telegram_file(bot, file_id: str, directory: str) -> dict[str, Any] | None:
    source = Path(directory) / "recognition-source.bin"
    await bot.download(file_id, destination=source)
    return await recognize_audio_file(source, directory)

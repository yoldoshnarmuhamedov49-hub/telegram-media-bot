from __future__ import annotations

import asyncio
import logging
import subprocess
from pathlib import Path
from typing import Any

from shazamio import Shazam

logger = logging.getLogger(__name__)


class ShazamError(RuntimeError):
    pass


_shazam = Shazam()


def _probe_duration(path: Path) -> float:
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
        return float((result.stdout or "0").strip() or 0)
    except Exception:
        return 0.0


def _extract_segment_sync(source: Path, target: Path) -> Path:
    duration = _probe_duration(source)
    start = 0.0
    if duration > 15:
        start = max(0.0, (duration / 2) - 7.5)
    result = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-ss",
            f"{start:.2f}",
            "-t",
            "15",
            "-i",
            str(source),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "44100",
            "-f",
            "wav",
            str(target),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    if result.returncode != 0 or not target.exists() or target.stat().st_size == 0:
        raise ShazamError(result.stderr.strip()[-400:] or "Audio ajratib olinmadi.")
    return target


async def extract_segment(source: Path, target: Path) -> Path:
    return await asyncio.to_thread(_extract_segment_sync, source, target)


async def close_shazam() -> None:
    try:
        await _shazam.close()
    except Exception as exc:
        logger.debug("Shazam close failed: %s", exc)


async def recognize_file(source: Path, workdir: str) -> dict[str, Any] | None:
    segment = Path(workdir) / "shazam-segment.wav"
    await extract_segment(source, segment)
    try:
        if hasattr(_shazam, "recognize"):
            result = await _shazam.recognize(str(segment))
        elif hasattr(_shazam, "recognize_song"):
            result = await _shazam.recognize_song(str(segment))
        else:
            logger.warning("Shazam client has no recognize method")
            return None
    except Exception as exc:
        logger.warning("Shazam recognition failed: %s", exc)
        return None
    finally:
        segment.unlink(missing_ok=True)
    track = (result or {}).get("track")
    if not track:
        return None
    title = (track.get("title") or "").strip()
    artist = (track.get("subtitle") or "").strip()
    if not title:
        return None
    images = track.get("images") or {}
    cover = images.get("coverart") or images.get("coverarthq") or images.get("background")
    genres = track.get("genres") or {}
    primary_genre = genres.get("primary") if isinstance(genres, dict) else None
    return {
        "title": title,
        "artist": artist,
        "cover": cover,
        "genre": primary_genre,
        "shazam_url": track.get("url"),
    }

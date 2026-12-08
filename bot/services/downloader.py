from __future__ import annotations

import asyncio
import logging
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import aiohttp
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

from bot.config import load_config
from bot.constants import (
    AUDIO_EXTENSIONS,
    IMAGE_EXTENSIONS,
    MAX_TRACK_DURATION,
    MAX_UPLOAD_SIZE,
    MIN_TRACK_DURATION,
    SEARCH_LIMIT,
    VIDEO_EXTENSIONS,
)

logger = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

_config = load_config()


class MediaDownloadError(RuntimeError):
    pass


class FileTooLargeError(MediaDownloadError):
    pass


def _base_opts() -> dict[str, Any]:
    options: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "socket_timeout": 30,
        "retries": 3,
        "fragment_retries": 3,
        "extractor_retries": 2,
        "file_access_retries": 2,
        "nocheckcertificate": False,
        "restrictfilenames": True,
        "trim_file_name": 80,
        "noplaylist": True,
        "geo_bypass": True,
        "http_headers": {
            "User-Agent": USER_AGENT,
            "Accept-Language": "en-US,en;q=0.9",
        },
    }
    if _config.cookies_path.exists() and _config.cookies_path.stat().st_size > 0:
        options["cookiefile"] = str(_config.cookies_path)
    try:
        import curl_cffi  # noqa: F401
        from yt_dlp.networking.impersonate import ImpersonateTarget

        options["impersonate"] = ImpersonateTarget(client="chrome")
    except Exception as exc:
        logger.debug("Impersonation unavailable: %s", exc)
    if shutil.which("deno"):
        options["js_runtimes"] = {"deno": {}}
    elif shutil.which("node"):
        options["js_runtimes"] = {"node": {}}
    return options


def _best_thumbnail(entry: dict[str, Any]) -> str | None:
    thumbnails = entry.get("thumbnails") or []
    if thumbnails:
        sorted_thumbs = sorted(
            (thumb for thumb in thumbnails if thumb.get("url")),
            key=lambda thumb: (thumb.get("width") or 0) * (thumb.get("height") or 0),
            reverse=True,
        )
        if sorted_thumbs:
            return sorted_thumbs[0]["url"]
    return entry.get("thumbnail")


def _clean_uploader(value: str | None) -> str:
    if not value:
        return ""
    cleaned = value.strip()
    cleaned = cleaned.removesuffix(" - Topic")
    return cleaned


def _search_sync(query: str, limit: int) -> list[dict[str, Any]]:
    options = _base_opts()
    options.update(
        {
            "extract_flat": "in_playlist",
            "skip_download": True,
            "playlistend": limit,
        }
    )
    with YoutubeDL(options) as ydl:
        info = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
    if not info:
        return []
    entries = info.get("entries") or []
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in entries:
        if not entry:
            continue
        duration = entry.get("duration")
        try:
            duration_int = int(float(duration)) if duration is not None else None
        except (TypeError, ValueError):
            duration_int = None
        if duration_int is None or duration_int < MIN_TRACK_DURATION:
            continue
        if duration_int > MAX_TRACK_DURATION:
            continue
        video_id = entry.get("id")
        if not video_id:
            webpage = entry.get("webpage_url") or entry.get("url") or ""
            match = re.search(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{6,})", webpage)
            video_id = match.group(1) if match else webpage
        if not video_id or video_id in seen:
            continue
        seen.add(str(video_id))
        title = entry.get("title") or "Noma'lum"
        performer = _clean_uploader(
            entry.get("uploader") or entry.get("channel") or entry.get("creator") or ""
        )
        webpage_url = entry.get("webpage_url") or entry.get("url")
        if not webpage_url and video_id:
            webpage_url = f"https://www.youtube.com/watch?v={video_id}"
        results.append(
            {
                "id": str(video_id),
                "title": str(title),
                "performer": performer,
                "duration": duration_int,
                "url": webpage_url,
                "thumbnail": _best_thumbnail(entry),
            }
        )
    return results


async def search(query: str, limit: int = SEARCH_LIMIT) -> list[dict[str, Any]]:
    try:
        return await asyncio.to_thread(_search_sync, query, limit)
    except DownloadError as exc:
        logger.warning("Search failed: %s", exc)
        return []
    except Exception as exc:
        logger.exception("Unexpected search error: %s", exc)
        return []


def _summarize_info(info: dict[str, Any] | None) -> dict[str, Any]:
    if not info:
        raise MediaDownloadError("Video ma'lumotlarini olishning imkoni bo'lmadi.")
    if info.get("_type") == "playlist" and info.get("entries"):
        entries = [entry for entry in info["entries"] if entry]
        if not entries:
            raise MediaDownloadError("Video topilmadi.")
        info = entries[0]
    duration = info.get("duration")
    try:
        duration_int = int(float(duration)) if duration is not None else None
    except (TypeError, ValueError):
        duration_int = None
    return {
        "id": str(info.get("id") or ""),
        "title": str(info.get("title") or "Video"),
        "uploader": _clean_uploader(info.get("uploader") or info.get("channel")),
        "duration": duration_int,
        "thumbnail": _best_thumbnail(info),
        "url": info.get("webpage_url") or info.get("original_url") or "",
        "extractor": str(info.get("extractor_key") or info.get("extractor") or ""),
    }


def _get_info_sync(url: str) -> dict[str, Any]:
    options = _base_opts()
    options["noplaylist"] = True
    with YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=False)
    return _summarize_info(info)


async def get_info(url: str) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(_get_info_sync, url)
    except MediaDownloadError:
        raise
    except Exception as exc:
        raise MediaDownloadError(str(exc)) from exc


def _find_largest(directory: str, extensions: set[str]) -> Path | None:
    candidates = [
        path
        for path in Path(directory).iterdir()
        if path.is_file()
        and path.suffix.lower() in extensions
        and not path.name.endswith((".part", ".ytdl"))
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_size)


def _download_video_sync(url: str, height: int, directory: str) -> tuple[Path, dict[str, Any]]:
    options = _base_opts()
    options.update(
        {
            "format": (
                f"bv*[height<={height}][ext=mp4]+ba[ext=m4a]/"
                f"bv*[height<={height}]+ba/"
                f"b[height<={height}]/b"
            ),
            "merge_output_format": "mp4",
            "outtmpl": str(Path(directory) / "video-%(id)s.%(ext)s"),
            "noplaylist": True,
            "overwrites": True,
            "max_filesize": MAX_UPLOAD_SIZE,
            "writethumbnail": False,
        }
    )
    try:
        with YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=True)
    except Exception as exc:
        message = str(exc).lower()
        if "max-filesize" in message or "larger than max" in message:
            raise FileTooLargeError("Fayl 50 MB limitidan katta.") from exc
        raise MediaDownloadError(str(exc)) from exc
    summary = _summarize_info(info)
    path = _find_largest(directory, VIDEO_EXTENSIONS)
    if path is None:
        raise MediaDownloadError("Video fayl yuklanmadi.")
    if path.stat().st_size > MAX_UPLOAD_SIZE:
        path.unlink(missing_ok=True)
        raise FileTooLargeError("Fayl 50 MB limitidan katta.")
    return path, summary


async def download_video(url: str, height: int, directory: str) -> tuple[Path, dict[str, Any]]:
    return await asyncio.to_thread(_download_video_sync, url, height, directory)


def _download_audio_sync(url: str, directory: str) -> tuple[Path, dict[str, Any]]:
    options = _base_opts()
    options.update(
        {
            "format": "bestaudio/best",
            "outtmpl": str(Path(directory) / "audio-%(id)s.%(ext)s"),
            "noplaylist": True,
            "overwrites": True,
            "max_filesize": MAX_UPLOAD_SIZE,
            "writethumbnail": False,
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                },
                {
                    "key": "FFmpegMetadata",
                    "add_metadata": True,
                    "add_chapters": False,
                },
            ],
        }
    )
    try:
        with YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=True)
    except Exception as exc:
        message = str(exc).lower()
        if "max-filesize" in message or "larger than max" in message:
            raise FileTooLargeError("Audio fayl 50 MB limitidan katta.") from exc
        raise MediaDownloadError(str(exc)) from exc
    summary = _summarize_info(info)
    path = _find_largest(directory, {".mp3"})
    if path is None:
        path = _find_largest(directory, AUDIO_EXTENSIONS)
    if path is None:
        raise MediaDownloadError("Audio fayl yuklanmadi.")
    if path.suffix.lower() != ".mp3":
        converted = Path(directory) / "converted.mp3"
        _run_ffmpeg(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(path),
                "-vn",
                "-acodec",
                "libmp3lame",
                "-b:a",
                "192k",
                str(converted),
            ]
        )
        path.unlink(missing_ok=True)
        path = converted
    if path.stat().st_size > MAX_UPLOAD_SIZE:
        path.unlink(missing_ok=True)
        raise FileTooLargeError("Audio fayl 50 MB limitidan katta.")
    return path, summary


async def download_audio(url: str, directory: str) -> tuple[Path, dict[str, Any]]:
    return await asyncio.to_thread(_download_audio_sync, url, directory)


def _download_media_sync(url: str, directory: str) -> list[Path]:
    options = _base_opts()
    options.update(
        {
            "format": "bv*+ba/b",
            "merge_output_format": "mp4",
            "outtmpl": str(Path(directory) / "media-%(autonumber)s-%(id)s.%(ext)s"),
            "noplaylist": False,
            "ignoreerrors": True,
            "overwrites": True,
            "max_filesize": MAX_UPLOAD_SIZE,
            "writethumbnail": False,
            "writesubtitles": False,
            "writeinfojson": False,
        }
    )
    try:
        with YoutubeDL(options) as ydl:
            ydl.extract_info(url, download=True)
    except Exception as exc:
        logger.warning("yt-dlp media download failed for %s: %s", url, exc)
    files: list[Path] = []
    for path in sorted(Path(directory).iterdir()):
        if not path.is_file():
            continue
        if path.suffix.lower() not in VIDEO_EXTENSIONS | IMAGE_EXTENSIONS:
            continue
        if path.name.endswith((".part", ".ytdl")):
            continue
        if path.stat().st_size > MAX_UPLOAD_SIZE:
            continue
        files.append(path)
    return files[:10]


def _json_unescape(value: str) -> str:
    return (
        value.replace("\\/", "/")
        .replace("\\u0026", "&")
        .replace("\\u003D", "=")
        .replace("\\u0025", "%")
        .replace("\\u002F", "/")
    )


def _extract_meta_urls(page: str, url: str) -> list[str]:
    patterns = [
        r'<meta[^>]+(?:property|name)=["\']og:video(?::url|:secure_url)?["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']og:video(?::url|:secure_url)?["\']',
        r'<meta[^>]+(?:property|name)=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']og:image["\']',
        r'<meta[^>]+(?:property|name)=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'<video[^>]+src=["\']([^"\']+)["\']',
    ]
    found: list[str] = []
    for pattern in patterns:
        found.extend(re.findall(pattern, page, flags=re.IGNORECASE))
    if "instagram.com" in url:
        found.extend(re.findall(r'"video_url":"([^"]+)"', page))
        found.extend(re.findall(r'"display_url":"([^"]+)"', page))
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in found:
        value = _json_unescape(item).replace("&amp;", "&")
        if value.startswith("//"):
            value = "https:" + value
        if not value.startswith(("http://", "https://")):
            continue
        if value in seen:
            continue
        seen.add(value)
        cleaned.append(value)
    return cleaned


async def _download_direct(session: aiohttp.ClientSession, url: str, path: Path) -> bool:
    try:
        async with session.get(url, allow_redirects=True) as response:
            if response.status != 200:
                return False
            size = 0
            with path.open("wb") as handle:
                async for chunk in response.content.iter_chunked(64 * 1024):
                    size += len(chunk)
                    if size > MAX_UPLOAD_SIZE:
                        handle.close()
                        path.unlink(missing_ok=True)
                        return False
                    handle.write(chunk)
            return path.exists() and path.stat().st_size > 0
    except Exception as exc:
        logger.debug("Direct media download failed: %s", exc)
        path.unlink(missing_ok=True)
        return False


async def _og_fallback(url: str, directory: str) -> list[Path]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept-Language": "en-US,en;q=0.9",
    }
    timeout = aiohttp.ClientTimeout(total=45)
    files: list[Path] = []
    try:
        async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
            async with session.get(url, allow_redirects=True) as response:
                if response.status != 200:
                    return []
                content_type = (response.headers.get("content-type") or "").lower()
                if content_type.startswith("image/"):
                    suffix = ".jpg"
                    if "png" in content_type:
                        suffix = ".png"
                    elif "webp" in content_type:
                        suffix = ".webp"
                    path = Path(directory) / f"direct{suffix}"
                    if await _download_direct(session, str(response.url), path):
                        return [path]
                    return []
                if content_type.startswith("video/"):
                    path = Path(directory) / "direct.mp4"
                    if await _download_direct(session, str(response.url), path):
                        return [path]
                    return []
                page = await response.text(errors="ignore")
            candidates = _extract_meta_urls(page, url)
            if not candidates:
                return []
            for index, candidate in enumerate(candidates[:10], start=1):
                lower = candidate.lower().split("?")[0]
                suffix = Path(lower).suffix
                if suffix not in VIDEO_EXTENSIONS | IMAGE_EXTENSIONS:
                    suffix = ".jpg"
                path = Path(directory) / f"meta-{index}{suffix}"
                if await _download_direct(session, candidate, path):
                    files.append(path)
    except Exception as exc:
        logger.warning("OG fallback failed for %s: %s", url, exc)
    return files


async def download_media(url: str, directory: str) -> list[Path]:
    files = await asyncio.to_thread(_download_media_sync, url, directory)
    if files:
        return files
    return await _og_fallback(url, directory)


def _run_ffmpeg(args: list[str], timeout: int = 180) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    if result.returncode != 0:
        raise MediaDownloadError(result.stderr.strip()[-500:] or "ffmpeg xatosi.")
    return result


def extract_mp3(video_path: Path, output_path: Path) -> Path:
    _run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(video_path),
            "-vn",
            "-acodec",
            "libmp3lame",
            "-b:a",
            "192k",
            "-id3v2_version",
            "3",
            str(output_path),
        ]
    )
    if not output_path.exists() or output_path.stat().st_size == 0:
        raise MediaDownloadError("MP3 fayl yaratilmadi.")
    return output_path


async def prepare_thumbnail(url: str | None, directory: str) -> Path | None:
    if not url:
        return None
    source = Path(directory) / "thumb-source"
    target = Path(directory) / "thumb.jpg"
    try:
        timeout = aiohttp.ClientTimeout(total=20)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            if not await _download_direct(session, url, source):
                return None
    except Exception:
        return None
    if not source.exists():
        return None
    for quality in ("5", "10"):
        try:
            _run_ffmpeg(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(source),
                    "-vf",
                    (
                        "scale=320:320:force_original_aspect_ratio=decrease,"
                        "pad=320:320:(ow-iw)/2:(oh-ih)/2:color=black"
                    ),
                    "-q:v",
                    quality,
                    str(target),
                ],
                timeout=60,
            )
        except Exception:
            continue
        if target.exists() and 0 < target.stat().st_size <= 200 * 1024:
            return target
    return None

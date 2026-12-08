import hashlib
import os
import re

import yt_dlp

YOUTUBE_URL_RE = re.compile(r"(?:https?://)?(?:www\.)?(?:youtube\.com/(?:watch\?.*v=|shorts/|live/)|youtu\.be/)[A-Za-z0-9_-]{5,}")

COOKIE_PATH = os.getenv("YT_COOKIES_PATH") or "cookies.txt"


def _base_opts(**overrides):
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "cookiefile": COOKIE_PATH if os.path.exists(COOKIE_PATH) else None,
    }
    opts.update(overrides)
    return opts


def compute_track_id(title, performer) -> str:
    key = (str(title or "") + "|" + str(performer or "")).encode("utf-8")
    return hashlib.sha1(key).hexdigest()[:16]


def format_duration(seconds) -> str:
    try:
        total = int(seconds or 0)
    except Exception:
        total = 0
    if total <= 0:
        return ""
    if total >= 3600:
        return "%d:%02d:%02d" % (total // 3600, (total % 3600) // 60, total % 60)
    return "%d:%02d" % (total // 60, total % 60)


def get_video_info(source: str) -> dict:
    ydl = yt_dlp.YoutubeDL(_base_opts())
    info = ydl.extract_info(source, download=False)
    return info if isinstance(info, dict) else {}


def search_tracks(query: str, limit: int = 10) -> list:
    ydl = yt_dlp.YoutubeDL(_base_opts())
    info = ydl.extract_info("ytsearch:" + str(query), download=False)
    entries = []
    if isinstance(info, dict):
        entries = info.get("entries") or []
    tracks = []
    for e in entries[:limit]:
        if not isinstance(e, dict):
            continue
        title = e.get("title") or ""
        performer = e.get("uploader") or e.get("channel") or ""
        tracks.append(
            {
                "track_id": compute_track_id(title, performer),
                "title": str(title),
                "performer": str(performer),
                "duration": e.get("duration") or 0,
                "thumbnail": str(e.get("thumbnail") or ""),
                "url": str(e.get("webpage_url") or e.get("id") or ""),
            }
        )
    return tracks


def download_audio(source: str, tmp_dir: str) -> dict:
    ydl = yt_dlp.YoutubeDL(
        {
            **_base_opts(),
            "format": "bestaudio/best",
            "outtmpl": os.path.join(tmp_dir, "audio.%(ext)s"),
            "postprocessors": [
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}
            ],
        }
    )
    info = ydl.extract_info(source, download=False)
    ydl.download([source])
    final_path = os.path.join(tmp_dir, "audio.mp3")
    if not os.path.exists(final_path):
        files = os.listdir(tmp_dir)
        final_path = os.path.join(tmp_dir, files[0]) if files else final_path
    return {
        "title": str(info.get("title") or ""),
        "performer": str(info.get("uploader") or info.get("channel") or ""),
        "duration": info.get("duration") or 0,
        "thumbnail": str(info.get("thumbnail") or ""),
        "file_path": final_path,
    }


def download_video(source: str, tmp_dir: str, max_height=None) -> dict:
    height_clause = "[height<=%d]" % int(max_height) if max_height else ""
    ydl = yt_dlp.YoutubeDL(
        {
            **_base_opts(),
            "format": "bestvideo" + height_clause + "+bestaudio/best" + height_clause,
            "outtmpl": os.path.join(tmp_dir, "video.%(ext)s"),
        }
    )
    info = ydl.extract_info(source, download=False)
    ydl.download([source])
    final_path = os.path.join(tmp_dir, "video.mp4")
    if not os.path.exists(final_path):
        files = os.listdir(tmp_dir)
        final_path = os.path.join(tmp_dir, files[0]) if files else final_path
    return {
        "title": str(info.get("title") or ""),
        "performer": str(info.get("uploader") or info.get("channel") or ""),
        "duration": info.get("duration") or 0,
        "thumbnail": str(info.get("thumbnail") or ""),
        "file_path": final_path,
    }

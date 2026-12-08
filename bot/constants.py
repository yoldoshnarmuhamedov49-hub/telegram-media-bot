from __future__ import annotations

import re

MAX_UPLOAD_SIZE = 49 * 1024 * 1024
MAX_BOT_DOWNLOAD = 20 * 1024 * 1024
SEARCH_PAGE_SIZE = 10
SEARCH_LIMIT = 40
MIN_TRACK_DURATION = 30
MAX_TRACK_DURATION = 15 * 60
SESSION_TTL_HOURS = 24
BROADCAST_RATE_PER_SECOND = 25
SELF_PING_INTERVAL_SECONDS = 10 * 60

URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)

YOUTUBE_RE = re.compile(
    r"https?://(?:www\.|m\.|music\.)?(?:youtube\.com/(?:watch\?|shorts/|live/|embed/)|youtu\.be/)",
    re.IGNORECASE,
)
INSTAGRAM_RE = re.compile(
    r"https?://(?:www\.)?instagram\.com/(?:p|reel|reels|tv|stories)/",
    re.IGNORECASE,
)
TIKTOK_RE = re.compile(
    r"https?://(?:www\.|vm\.|vt\.|m\.)?tiktok\.com/",
    re.IGNORECASE,
)
PINTEREST_RE = re.compile(
    r"https?://(?:www\.)?(?:pin\.it/|pinterest\.[a-z.]+/pin/)",
    re.IGNORECASE,
)
TELEGRAM_STORY_RE = re.compile(
    r"https?://(?:www\.)?t\.me/[^/\s]+/s/\d+",
    re.IGNORECASE,
)

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".ts"}
AUDIO_EXTENSIONS = {".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".flac", ".webm"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}

STAT_DOWNLOADS = "stat_downloads"
STAT_SHAZAM = "stat_shazam"
STAT_SEARCHES = "stat_searches"
SETTING_SIGNATURE = "caption_signature"

from __future__ import annotations

import re

MAX_UPLOAD_SIZE = 49 * 1024 * 1024
MAX_BOT_DOWNLOAD = 20 * 1024 * 1024
SEARCH_PAGE_SIZE = 10
SEARCH_LIMIT = 50
MIN_TRACK_DURATION = 0
MAX_TRACK_DURATION = 24 * 60 * 60
SESSION_TTL_HOURS = 24
BROADCAST_RATE_PER_SECOND = 25
SELF_PING_INTERVAL_SECONDS = 180
KEEP_ALIVE_INTERVAL_SECONDS = 180
HOURLY_PROMO_INTERVAL_SECONDS = 60 * 60

ALLOWED_UPDATES = [
    "message",
    "callback_query",
    "my_chat_member",
    "chat_member",
    "chat_join_request",
]

SETTING_SIGNATURE = "caption_ad"
SETTING_CAPTION_AD = "caption_ad"
STAT_DOWNLOADS = "stat_downloads"
STAT_SHAZAM = "stat_shazam"
STAT_SEARCHES = "stat_searches"
SETTING_SUB_VERSION = "sub_version"
SETTING_AUTO_BROADCAST_MODE = "auto_broadcast_mode"
SETTING_HOURLY_PROMO_ENABLED = "hourly_promo_enabled"
SETTING_LAST_HOURLY_PROMO_TS = "last_hourly_promo_ts"
SETTING_AI_ENABLED = "ai_enabled"
SETTING_MUSIC_SEARCH_ENABLED = "music_search_enabled"
SETTING_RECOGNITION_ENABLED = "recognition_enabled"
AI_PRICE_UZS = 10000
AI_SUBSCRIPTION_DAYS = 30
PAYMENT_CARD_NUMBER = "5614 6830 1549 1525"
PAYMENT_CARD_LABEL = "Uzcard"

ADMIN_TEXT_BROADCAST_MENU = "📢 Hammaga xabar"
ADMIN_TEXT_AUTO_OFF = "🟢 Avto-Rassilka: OFF"
ADMIN_TEXT_AUTO_ON = "🔴 Avto-Rassilka: ON"
ADMIN_TEXT_PANEL = "⚙️ Admin Panel"
ADMIN_TEXT_STATS = "📊 Statistika"
ADMIN_TEXT_CANCEL = "❌ Bekor qilish"
ADMIN_MENU_TEXTS = {
    ADMIN_TEXT_BROADCAST_MENU,
    ADMIN_TEXT_AUTO_OFF,
    ADMIN_TEXT_AUTO_ON,
    ADMIN_TEXT_PANEL,
    ADMIN_TEXT_STATS,
    ADMIN_TEXT_CANCEL,
}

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

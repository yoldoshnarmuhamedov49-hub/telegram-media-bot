from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Config:
    bot_token: str
    admin_id: int
    port: int
    database_url: str
    webhook_base_url: str | None
    webhook_secret: str
    project_root: Path
    data_dir: Path
    cookies_path: Path

    @property
    def webhook_path(self) -> str:
        return "/webhook"

    @property
    def webhook_url(self) -> str | None:
        if not self.webhook_base_url:
            return None
        return f"{self.webhook_base_url.rstrip('/')}{self.webhook_path}"


def _clean(value: str | None) -> str:
    return (value or "").strip()


@lru_cache(maxsize=1)
def load_config() -> Config:
    load_dotenv(PROJECT_ROOT / ".env", override=False)

    bot_token = _clean(os.getenv("BOT_TOKEN"))
    if not bot_token or ":" not in bot_token:
        raise RuntimeError("BOT_TOKEN is missing or invalid. Set it in the environment or .env file.")

    raw_admin = _clean(os.getenv("ADMIN_ID"))
    if not raw_admin.isdigit():
        raise RuntimeError("ADMIN_ID must be a numeric Telegram user id.")
    admin_id = int(raw_admin)

    raw_port = _clean(os.getenv("PORT")) or "10000"
    try:
        port = int(raw_port)
    except ValueError as exc:
        raise RuntimeError("PORT must be an integer.") from exc

    database_url = _clean(os.getenv("DATABASE_URL")) or "sqlite+aiosqlite:///./data/bot.db"

    webhook_base = _clean(os.getenv("RENDER_EXTERNAL_URL")) or _clean(os.getenv("WEBHOOK_URL"))
    webhook_base = webhook_base.rstrip("/") or None

    webhook_secret = _clean(os.getenv("WEBHOOK_SECRET"))
    if not webhook_secret:
        webhook_secret = hashlib.sha256(bot_token.encode("utf-8")).hexdigest()[:32]

    data_dir = PROJECT_ROOT / "data"
    cookies_path = PROJECT_ROOT / "cookies.txt"

    return Config(
        bot_token=bot_token,
        admin_id=admin_id,
        port=port,
        database_url=database_url,
        webhook_base_url=webhook_base,
        webhook_secret=webhook_secret,
        project_root=PROJECT_ROOT,
        data_dir=data_dir,
        cookies_path=cookies_path,
    )

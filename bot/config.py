import os

from dotenv import dotenv_values

_env_values = dotenv_values(".env")

BOT_TOKEN = _env_values.get("BOT_TOKEN") or os.getenv("BOT_TOKEN") or ""
ADMIN_ID = int(_env_values.get("ADMIN_ID") or os.getenv("ADMIN_ID") or 0)
PORT = int(_env_values.get("PORT") or os.getenv("PORT") or 10000)
DATABASE_URL = _env_values.get("DATABASE_URL") or os.getenv("DATABASE_URL") or "sqlite+aiosqlite:///./data/bot.db"

_webhook_base = os.getenv("WEBHOOK_URL") or os.getenv("RENDER_EXTERNAL_URL") or ""
WEBHOOK_URL = _webhook_base.rstrip("/") if _webhook_base else ""
WEBHOOK_SECRET = _env_values.get("WEBHOOK_SECRET") or os.getenv("WEBHOOK_SECRET") or ""

if DATABASE_URL.startswith("postgres://") or DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+asyncpg://", 1).replace(
        "postgresql://", "postgresql+asyncpg://", 1
    )

YT_COOKIES_PATH = os.getenv("YT_COOKIES_PATH") or "cookies.txt"

DOWNLOAD_DIR = os.getenv("DOWNLOAD_DIR") or "downloads"


def get_webhook_full_url() -> str:
    if WEBHOOK_URL:
        return WEBHOOK_URL + "/webhook"
    render_external = os.getenv("RENDER_EXTERNAL_URL") or ""
    if render_external:
        return render_external.rstrip("/") + "/webhook"
    if os.getenv("RENDER"):
        render_service_name = os.getenv("RENDER_SERVICE_NAME") or "telegram-media-bot"
        return "https://" + render_service_name + ".onrender.com/webhook"
    return ""

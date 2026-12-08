from __future__ import annotations

import asyncio
import compileall
import shutil
import sys
from pathlib import Path

import aiohttp
from sqlalchemy import inspect

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bot.config import load_config
from bot.database import close_db, engine, init_db


async def _check_database() -> list[str]:
    await init_db()
    async with engine.connect() as connection:
        tables = await connection.run_sync(lambda sync: inspect(sync).get_table_names())
    await close_db()
    return tables


async def _check_telegram(token: str) -> tuple[int, str]:
    timeout = aiohttp.ClientTimeout(total=30)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(f"https://api.telegram.org/bot{token}/getMe") as response:
            payload = await response.json()
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram getMe failed: {payload.get('description')}")
    result = payload["result"]
    return int(result["id"]), str(result["username"])


async def main() -> int:
    print("[1/5] Compiling Python sources...")
    if not compileall.compile_dir(str(ROOT / "bot"), quiet=1, force=True):
        print("FAILED: compileall reported errors")
        return 1
    print("OK: all modules compile")

    print("[2/5] Checking system binaries...")
    missing = [name for name in ("ffmpeg", "ffprobe") if shutil.which(name) is None]
    js_runtime = next((name for name in ("deno", "node") if shutil.which(name)), None)
    if missing or js_runtime is None:
        if missing:
            print(f"FAILED: missing binaries: {', '.join(missing)}")
        if js_runtime is None:
            print("FAILED: missing JavaScript runtime (deno or node)")
        return 1
    print(f"OK: ffmpeg, ffprobe and {js_runtime} found")

    print("[3/5] Loading configuration...")
    config = load_config()
    print(f"OK: ADMIN_ID={config.admin_id}, PORT={config.port}, WEBHOOK={'yes' if config.webhook_url else 'no'}")
    print(f"OK: DATABASE_URL={config.database_url}")

    print("[4/5] Creating database tables...")
    tables = await _check_database()
    expected = {
        "users",
        "audio_cache",
        "media_cache",
        "channels",
        "known_chats",
        "chat_join_requests",
        "bot_settings",
        "download_stats",
        "sessions",
    }
    missing_tables = expected - set(tables)
    if missing_tables:
        print(f"FAILED: missing tables: {', '.join(sorted(missing_tables))}")
        return 1
    print(f"OK: tables created: {', '.join(sorted(tables))}")

    print("[5/5] Checking Telegram Bot API...")
    bot_id, username = await _check_telegram(config.bot_token)
    print(f"OK: connected as @{username} (id={bot_id})")
    print("SELF-TEST PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

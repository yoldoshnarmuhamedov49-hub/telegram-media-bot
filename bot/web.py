from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import time
from typing import Any

import aiohttp
from aiogram import Bot, Dispatcher
from aiogram.types import Update
from aiohttp import web

from bot.config import Config, load_config
from bot.constants import KEEP_ALIVE_INTERVAL_SECONDS
from bot.miniapp_api import register_miniapp_routes

logger = logging.getLogger(__name__)

NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
}


async def _process_update(bot: Bot, dp: Dispatcher, update: Update) -> None:
    try:
        await dp.feed_webhook_update(bot, update)
    except Exception as exc:
        logger.exception("Webhook update processing failed: %s", exc)


def create_web_app(
    *,
    bot: Bot,
    dp: Dispatcher,
    config: Config,
    webhook_enabled: bool,
    background_tasks: set[asyncio.Task[Any]],
) -> web.Application:
    app = web.Application()
    register_miniapp_routes(app, config)

    async def health(_request: web.Request) -> web.Response:
        payload = {"status": "alive", "ts": int(time.time())}
        return web.json_response(payload, headers=dict(NO_CACHE_HEADERS))

    app.router.add_get("/", health)
    app.router.add_get("/health", health)

    if webhook_enabled:

        async def webhook(request: web.Request) -> web.Response:
            secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token") or ""
            if not hmac.compare_digest(secret, config.webhook_secret):
                return web.Response(status=403, headers=dict(NO_CACHE_HEADERS))
            try:
                payload = await request.json()
                update = Update.model_validate(payload, context={"bot": bot})
            except Exception as exc:
                logger.warning("Invalid webhook payload: %s", exc)
                return web.json_response({"ok": True}, headers=dict(NO_CACHE_HEADERS))
            task = asyncio.create_task(_process_update(bot, dp, update))
            background_tasks.add(task)
            task.add_done_callback(background_tasks.discard)
            return web.json_response({"ok": True}, headers=dict(NO_CACHE_HEADERS))

        app.router.add_post(config.webhook_path, webhook)

    return app


DEFAULT_EXTERNAL_BASE = "https://melody-music-station-bot.onrender.com"


async def _resolve_external_base(bot: Bot | None, config: Config | None) -> str:
    if config is not None and config.webhook_base_url:
        return config.webhook_base_url.rstrip("/")
    env_base = (os.getenv("RENDER_EXTERNAL_URL") or os.getenv("WEBHOOK_URL") or "").strip()
    if env_base:
        return env_base.rstrip("/")
    if bot is not None:
        try:
            info = await bot.get_webhook_info()
            url = info.url or ""
            if url:
                url = url.removesuffix("/webhook")
                return url.rstrip("/")
        except Exception as exc:
            logger.debug("Webhook info resolve failed: %s", exc)
    return DEFAULT_EXTERNAL_BASE


async def keep_alive_loop(bot: Bot | None = None, config: Config | None = None) -> None:
    if config is None:
        try:
            config = load_config()
        except Exception as exc:
            logger.warning("Keep-alive config load failed: %s", exc)
            config = None
    timeout = aiohttp.ClientTimeout(total=20)
    headers = {
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "User-Agent": "Mozilla/5.0",
    }
    async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
        while True:
            base = await _resolve_external_base(bot, config)
            if base:
                url = f"{base}/health?ts={int(time.time())}"
                cache_buster = hashlib.sha256(url.encode("utf-8")).hexdigest()[:6]
                _ = cache_buster
                try:
                    async with session.get(url) as response:
                        await response.read()
                        logger.info("Keep-alive %s -> %s", url, response.status)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("Keep-alive failed: %s", exc)
            await asyncio.sleep(KEEP_ALIVE_INTERVAL_SECONDS)


async def self_ping_loop(config: Config) -> None:
    await keep_alive_loop(bot=None, config=config)

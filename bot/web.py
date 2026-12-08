from __future__ import annotations

import asyncio
import hmac
import logging
from typing import Any

import aiohttp
from aiogram import Bot, Dispatcher
from aiogram.types import Update
from aiohttp import web

from bot.config import Config
from bot.constants import SELF_PING_INTERVAL_SECONDS

logger = logging.getLogger(__name__)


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

    async def health(_request: web.Request) -> web.Response:
        return web.json_response({"status": "ok"})

    app.router.add_get("/", health)
    app.router.add_get("/health", health)

    if webhook_enabled:

        async def webhook(request: web.Request) -> web.Response:
            secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token") or ""
            if not hmac.compare_digest(secret, config.webhook_secret):
                return web.Response(status=403)
            try:
                payload = await request.json()
                update = Update.model_validate(payload, context={"bot": bot})
            except Exception as exc:
                logger.warning("Invalid webhook payload: %s", exc)
                return web.json_response({"ok": True})
            task = asyncio.create_task(_process_update(bot, dp, update))
            background_tasks.add(task)
            task.add_done_callback(background_tasks.discard)
            return web.json_response({"ok": True})

        app.router.add_post(config.webhook_path, webhook)

    return app


async def self_ping_loop(config: Config) -> None:
    if not config.webhook_base_url:
        return
    url = f"{config.webhook_base_url.rstrip('/')}/health"
    timeout = aiohttp.ClientTimeout(total=20)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        while True:
            await asyncio.sleep(SELF_PING_INTERVAL_SECONDS)
            try:
                async with session.get(url) as response:
                    await response.read()
                    logger.info("Self-ping %s -> %s", url, response.status)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Self-ping failed: %s", exc)

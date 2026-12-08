import asyncio
import logging

import aiohttp
from aiohttp import web

from aiogram import Bot, Dispatcher
from aiogram.types import Update

from bot import config, database as db
from bot.client import bot, create_dispatcher

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("telegram_media_bot")


async def health_check(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


async def webhook_handler(request: web.Request) -> web.Response:
    payload = await request.json()
    update = Update.de_json(payload, bot)
    if update is not None:
        await dp.feed_update(bot, update)
    return web.json_response({"ok": True})


async def self_ping_loop(stop_event: asyncio.Event) -> None:
    interval = 600
    base = config.get_webhook_full_url() or ("http://0.0.0.0:%d" % config.PORT)
    url = base.rstrip("/") + "/health"
    async with aiohttp.ClientSession() as session:
        while not stop_event.is_set():
            try:
                async with session.get(url) as resp:
                    if resp.status != 200:
                        log.warning("self ping status=%s", resp.status)
            except Exception:
                log.warning("self ping error")
            await asyncio.sleep(interval)


async def main() -> None:
    global dp
    await db.init_db()
    dp = create_dispatcher()
    webhook_url = config.get_webhook_full_url()
    if webhook_url:
        await bot.set_webhook(url=webhook_url, secret_token=config.WEBHOOK_SECRET or None)
        app = web.Application()
        app.router.add_get("/", health_check)
        app.router.add_get("/health", health_check)
        app.router.add_post("/webhook", webhook_handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", config.PORT)
        await site.start()
        stop_event = asyncio.Event()
        task = asyncio.create_task(self_ping_loop(stop_event))
        log.info("webhook mode url=%s", webhook_url)
        try:
            while not stop_event.is_set():
                await asyncio.sleep(3600)
        finally:
            task.cancel()
            try:
                await task
            except Exception:
                pass
            try:
                await runner.cleanup()
            except Exception:
                pass
    else:
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot=bot, allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    asyncio.run(main())

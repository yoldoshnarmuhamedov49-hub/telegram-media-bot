from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, MenuButtonWebApp, WebAppInfo
from aiohttp import web

from bot.config import load_config
from bot.constants import ALLOWED_UPDATES
from bot.database import close_db, init_db
from bot.handlers import admin, ai_handler, fallback, media, search, shazam, start
from bot.middlewares.subscription import SubscriptionMiddleware
from bot.middlewares.user import UserMiddleware
from bot.services.broadcast import hourly_promo_loop
from bot.services.shazam import close_shazam
from bot.web import create_web_app, keep_alive_loop

logger = logging.getLogger(__name__)


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)


def _setup_dispatcher() -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())

    user_middleware = UserMiddleware()
    subscription_middleware = SubscriptionMiddleware()
    dp.message.outer_middleware(user_middleware)
    dp.callback_query.outer_middleware(user_middleware)
    dp.message.outer_middleware(subscription_middleware)
    dp.callback_query.outer_middleware(subscription_middleware)

    # Audit order: chat events/start/check_sub, admin menu/FSM/auto filter,
    # Shazam media, URL downloader, text music search, fallback last.
    dp.include_router(start.router)
    dp.include_router(admin.router)
    dp.include_router(ai_handler.router)
    dp.include_router(media.router)
    dp.include_router(shazam.router)
    dp.include_router(search.router)
    dp.include_router(fallback.router)
    return dp


async def _set_commands(bot: Bot) -> None:
    await bot.set_my_commands(
        [
            BotCommand(command="start", description="Boshlash"),
            BotCommand(command="help", description="Yordam"),
            BotCommand(command="admin", description="Admin panel"),
        ]
    )


async def _cancel_tasks(tasks: list[asyncio.Task[Any]]) -> None:
    for task in tasks:
        if not task.done():
            task.cancel()
    for task in tasks:
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def _run() -> None:
    config = load_config()
    await init_db()

    session = AiohttpSession(timeout=300)
    bot = Bot(
        token=config.bot_token,
        session=session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = _setup_dispatcher()

    @dp.errors()
    async def error_handler(event) -> bool:
        logger.exception("Unhandled update error", exc_info=event.exception)
        return True

    await _set_commands(bot)

    background_tasks: set[asyncio.Task[Any]] = set()
    webhook_enabled = bool(config.webhook_base_url and config.webhook_url)
    app = create_web_app(
        bot=bot,
        dp=dp,
        config=config,
        webhook_enabled=webhook_enabled,
        background_tasks=background_tasks,
    )
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host="0.0.0.0", port=config.port)
    await site.start()
    logger.info("Health server listening on 0.0.0.0:%s", config.port)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except (NotImplementedError, RuntimeError):
            logger.debug("Signal handler unavailable for %s", sig)

    background_loops: list[asyncio.Task[Any]] = [
        asyncio.create_task(keep_alive_loop(bot, config)),
        asyncio.create_task(hourly_promo_loop(bot)),
    ]
    polling_task: asyncio.Task[Any] | None = None

    try:
        if webhook_enabled:
            assert config.webhook_url is not None
            await bot.set_webhook(
                url=config.webhook_url,
                secret_token=config.webhook_secret,
                allowed_updates=ALLOWED_UPDATES,
                drop_pending_updates=True,
            )
            logger.info("Webhook set to %s", config.webhook_url)
            try:
                miniapp_url = config.webhook_url.rsplit("/webhook", 1)[0] + "/app?v=ny2026"
                await bot.set_chat_menu_button(
                    menu_button=MenuButtonWebApp(text="🎵 Mini App", web_app=WebAppInfo(url=miniapp_url))
                )
            except Exception as exc:
                logger.warning("Mini App menu button set failed: %s", exc)
            await stop_event.wait()
        else:
            await bot.delete_webhook(drop_pending_updates=True)
            logger.info("Polling mode started")
            polling_task = asyncio.create_task(
                dp.start_polling(
                    bot,
                    allowed_updates=ALLOWED_UPDATES,
                    handle_as_tasks=True,
                )
            )
            stop_task = asyncio.create_task(stop_event.wait())
            done, _pending = await asyncio.wait(
                {polling_task, stop_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if polling_task in done:
                stop_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await stop_task
                if not polling_task.cancelled():
                    exc = polling_task.exception()
                    if exc is not None:
                        logger.error("Polling stopped unexpectedly", exc_info=exc)
                        raise exc
            else:
                polling_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await polling_task
    finally:
        logger.info("Shutting down")
        await _cancel_tasks(background_loops)
        if polling_task is not None and not polling_task.done():
            polling_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await polling_task
        for task in list(background_tasks):
            task.cancel()
        if background_tasks:
            await asyncio.gather(*background_tasks, return_exceptions=True)
        await runner.cleanup()
        await close_shazam()
        await bot.session.close()
        await close_db()


def main() -> None:
    _setup_logging()
    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        logger.info("Stopped by user")


if __name__ == "__main__":
    main()

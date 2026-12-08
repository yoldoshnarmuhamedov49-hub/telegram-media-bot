from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.config import load_config
from bot.constants import BROADCAST_RATE_PER_SECOND, HOURLY_PROMO_INTERVAL_SECONDS
from bot.database import (
    get_promo_rows,
    get_setting,
    mark_user_inactive,
    set_int_setting,
    update_last_promo_msg_id,
)
from bot.utils import utcnow

logger = logging.getLogger(__name__)
_config = load_config()

ProgressCallback = Callable[[int, int, int, int, int], Awaitable[None]]

HOURLY_PROMO_TEXT = (
    "📢 <b>Botimizda reklama xizmati mavjud!</b>\n\n"
    "Kanal, guruh, bot yoki biznesingizni faol obunachilarga samarali reklama qilmoqchimisiz? "
    "Murojaat uchun pastdagi tugmani bosing 👇"
)


def hourly_promo_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📩 Murojaat qilish", url="https://t.me/THE_VENOX")]
        ]
    )


async def run_broadcast(
    *,
    bot: Bot,
    user_ids: list[int],
    mode: str,
    from_chat_id: int,
    message_id: int,
    reply_markup: InlineKeyboardMarkup | None = None,
    progress: ProgressCallback | None = None,
) -> dict[str, int]:
    total = len(user_ids)
    sent = 0
    blocked = 0
    failed = 0
    delay = 1.0 / BROADCAST_RATE_PER_SECOND
    copy_mode = mode != "forward" or reply_markup is not None

    for index, user_id in enumerate(user_ids, start=1):
        delivered = False
        for _attempt in range(3):
            try:
                if copy_mode:
                    await bot.copy_message(
                        chat_id=user_id,
                        from_chat_id=from_chat_id,
                        message_id=message_id,
                        reply_markup=reply_markup,
                    )
                else:
                    await bot.forward_message(
                        chat_id=user_id,
                        from_chat_id=from_chat_id,
                        message_id=message_id,
                    )
                sent += 1
                delivered = True
                break
            except TelegramRetryAfter as exc:
                logger.warning("Broadcast flood wait: %s seconds", exc.retry_after)
                await asyncio.sleep(exc.retry_after + 1)
            except TelegramForbiddenError:
                blocked += 1
                await mark_user_inactive(user_id)
                delivered = True
                break
            except TelegramBadRequest as exc:
                logger.debug("Broadcast bad request for %s: %s", user_id, exc)
                failed += 1
                delivered = True
                break
            except Exception as exc:
                logger.warning("Broadcast failed for %s: %s", user_id, exc)
                failed += 1
                delivered = True
                break
        if not delivered:
            failed += 1
        if progress is not None and (index % 25 == 0 or index == total):
            try:
                await progress(index, total, sent, blocked, failed)
            except Exception as exc:
                logger.debug("Broadcast progress callback failed: %s", exc)
        await asyncio.sleep(delay)

    return {"total": total, "sent": sent, "blocked": blocked, "failed": failed}


async def copy_message_to_users(
    *,
    bot: Bot,
    user_ids: list[int],
    from_chat_id: int,
    message_id: int,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> dict[str, int]:
    return await run_broadcast(
        bot=bot,
        user_ids=user_ids,
        mode="copy",
        from_chat_id=from_chat_id,
        message_id=message_id,
        reply_markup=reply_markup,
        progress=None,
    )


async def send_hourly_promo(bot: Bot, *, only_admin: bool = False) -> dict[str, int]:
    if only_admin:
        rows = [{"user_id": _config.admin_id, "last_promo_msg_id": None}]
    else:
        rows = await get_promo_rows()
    sent = 0
    blocked = 0
    failed = 0
    keyboard = hourly_promo_keyboard()
    for row in rows:
        user_id = int(row["user_id"])
        old_message_id = row.get("last_promo_msg_id")
        if old_message_id:
            try:
                await bot.delete_message(chat_id=user_id, message_id=int(old_message_id))
            except Exception as exc:
                logger.debug("Old promo delete skipped for %s: %s", user_id, exc)
        try:
            message = await bot.send_message(
                chat_id=user_id,
                text=HOURLY_PROMO_TEXT,
                reply_markup=keyboard,
                parse_mode="HTML",
            )
            sent += 1
            if not only_admin:
                await update_last_promo_msg_id(user_id, message.message_id)
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after + 1)
            try:
                message = await bot.send_message(
                    chat_id=user_id,
                    text=HOURLY_PROMO_TEXT,
                    reply_markup=keyboard,
                    parse_mode="HTML",
                )
                sent += 1
                if not only_admin:
                    await update_last_promo_msg_id(user_id, message.message_id)
            except Exception as exc2:
                logger.warning("Hourly promo retry failed for %s: %s", user_id, exc2)
                failed += 1
        except TelegramForbiddenError:
            blocked += 1
            if not only_admin:
                await mark_user_inactive(user_id)
        except Exception as exc:
            logger.warning("Hourly promo failed for %s: %s", user_id, exc)
            failed += 1
        await asyncio.sleep(0.05)
    if not only_admin:
        await set_int_setting("last_hourly_promo_ts", int(utcnow().timestamp()))
    return {"total": len(rows), "sent": sent, "blocked": blocked, "failed": failed}


async def hourly_promo_loop(bot: Bot) -> None:
    while True:
        try:
            enabled_raw = await get_setting("hourly_promo_enabled", "1")
            if str(enabled_raw or "1") != "1":
                await asyncio.sleep(HOURLY_PROMO_INTERVAL_SECONDS)
                continue
            last_raw = await get_setting("last_hourly_promo_ts", "0")
            try:
                last_ts = int(last_raw or "0")
            except (TypeError, ValueError):
                last_ts = 0
            now_ts = int(time.time())
            if last_ts == 0:
                await asyncio.sleep(30)
                await send_hourly_promo(bot)
                await asyncio.sleep(HOURLY_PROMO_INTERVAL_SECONDS)
                continue
            wait_seconds = HOURLY_PROMO_INTERVAL_SECONDS - (now_ts - last_ts)
            if wait_seconds > 0:
                await asyncio.sleep(min(wait_seconds, HOURLY_PROMO_INTERVAL_SECONDS))
                continue
            await send_hourly_promo(bot)
            await asyncio.sleep(HOURLY_PROMO_INTERVAL_SECONDS)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Hourly promo loop error: %s", exc)
            await asyncio.sleep(60)

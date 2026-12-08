from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.types import InlineKeyboardMarkup

from bot.constants import BROADCAST_RATE_PER_SECOND
from bot.database import mark_user_inactive

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, int, int, int], Awaitable[None]]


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
            except Exception:
                pass
        await asyncio.sleep(delay)

    return {
        "total": total,
        "sent": sent,
        "blocked": blocked,
        "failed": failed,
    }

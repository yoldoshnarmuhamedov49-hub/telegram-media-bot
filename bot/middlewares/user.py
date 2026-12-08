from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

from bot.database import upsert_user

logger = logging.getLogger(__name__)
_last_seen: dict[int, float] = {}
_SEEN_INTERVAL = 60.0


class UserMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        if user is not None and not user.is_bot:
            now = time.monotonic()
            if now - _last_seen.get(user.id, 0.0) >= _SEEN_INTERVAL:
                if len(_last_seen) > 50000:
                    _last_seen.clear()
                try:
                    await upsert_user(user)
                    _last_seen[user.id] = now
                except Exception as exc:
                    logger.warning("User upsert failed for %s: %s", user.id, exc)
        return await handler(event, data)

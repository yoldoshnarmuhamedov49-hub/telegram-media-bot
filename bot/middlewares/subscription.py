from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware, Bot
from aiogram.types import CallbackQuery, Message, TelegramObject

from bot.config import load_config
from bot.database import get_channels, upsert_user
from bot.services.subscriptions import (
    get_missing_channels,
    missing_subscription_keyboard,
    missing_subscription_text,
)
from bot.utils import safe_edit_text

logger = logging.getLogger(__name__)
_config = load_config()


def _event_chat_type(event: TelegramObject) -> str | None:
    chat = getattr(event, "chat", None)
    if chat is not None:
        return getattr(chat, "type", None)
    message = getattr(event, "message", None)
    if message is not None and getattr(message, "chat", None) is not None:
        return getattr(message.chat, "type", None)
    return None


def _event_chat_id(event: TelegramObject) -> int | None:
    chat = getattr(event, "chat", None)
    if chat is not None:
        return getattr(chat, "id", None)
    message = getattr(event, "message", None)
    if message is not None and getattr(message, "chat", None) is not None:
        return getattr(message.chat, "id", None)
    return None


class SubscriptionMiddleware(BaseMiddleware):
    def __init__(self) -> None:
        self._last_prompt: dict[int, float] = {}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if not isinstance(event, (Message, CallbackQuery)):
            return await handler(event, data)

        user = data.get("event_from_user")
        bot: Bot | None = data.get("bot")
        if user is None or bot is None:
            return await handler(event, data)

        chat_type = _event_chat_type(event)
        if chat_type != "private":
            return await handler(event, data)

        try:
            await upsert_user(user)
        except Exception as exc:
            logger.warning("Subscription user upsert failed for %s: %s", user.id, exc)

        if user.id == _config.admin_id:
            return await handler(event, data)

        if isinstance(event, CallbackQuery) and event.data == "check_sub":
            return await handler(event, data)

        channels = await get_channels()
        if not channels:
            return await handler(event, data)

        missing = await get_missing_channels(bot, user.id, channels, force=True)
        if not missing:
            return await handler(event, data)

        text = missing_subscription_text(missing)
        markup = missing_subscription_keyboard(missing)

        if isinstance(event, CallbackQuery):
            missing_titles = ", ".join(channel.title for channel in missing[:3])
            alert_text = "❌ Siz hali barcha guruh va kanallarga obuna bo'lmagansiz!"
            if missing_titles:
                alert_text += f"\nQolgan: {missing_titles}"
            await event.answer(alert_text, show_alert=True)
            if event.message is not None:
                await safe_edit_text(event.message, text, reply_markup=markup)
            return None

        if isinstance(event, Message):
            now = time.monotonic()
            if len(self._last_prompt) > 10000:
                cutoff = now - 300
                self._last_prompt = {
                    uid: ts for uid, ts in self._last_prompt.items() if ts >= cutoff
                }
            last = self._last_prompt.get(user.id, 0.0)
            msg_text = event.text or ""
            force_prompt = msg_text.startswith("/start")
            if force_prompt or now - last >= 5:
                self._last_prompt[user.id] = now
                try:
                    await bot.send_message(event.chat.id, text, reply_markup=markup)
                except Exception as exc:
                    logger.debug("Subscription prompt send failed: %s", exc)
        return None

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware, Bot
from aiogram.types import CallbackQuery, Message, TelegramObject

from bot.config import load_config
from bot.database import get_channels
from bot.services.subscriptions import (
    get_missing_channels,
    subscription_keyboard,
    subscription_text,
)
from bot.utils import safe_edit_text

_config = load_config()


class SubscriptionMiddleware(BaseMiddleware):
    def __init__(self) -> None:
        self._last_prompt: dict[int, float] = {}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        bot: Bot | None = data.get("bot")
        if user is None or bot is None or user.id == _config.admin_id:
            return await handler(event, data)

        if isinstance(event, CallbackQuery) and event.data == "sub:check":
            return await self._handle_check(bot, event)

        channels = await get_channels()
        if not channels:
            return await handler(event, data)

        missing = await get_missing_channels(bot, user.id, channels)
        if not missing:
            return await handler(event, data)

        if isinstance(event, CallbackQuery):
            await event.answer("❗️ Avval kanallarga obuna bo'ling.", show_alert=True)
            await self._send_prompt(bot, event.message.chat.id if event.message else None)
            return None

        if isinstance(event, Message):
            now = time.monotonic()
            if len(self._last_prompt) > 10000:
                cutoff = now - 300
                self._last_prompt = {
                    uid: ts for uid, ts in self._last_prompt.items() if ts >= cutoff
                }
            last = self._last_prompt.get(user.id, 0.0)
            if now - last >= 5:
                self._last_prompt[user.id] = now
                await self._send_prompt(bot, event.chat.id)
        return None

    async def _send_prompt(self, bot: Bot, chat_id: int | None) -> None:
        if chat_id is None:
            return
        channels = await get_channels()
        try:
            await bot.send_message(
                chat_id,
                subscription_text(),
                reply_markup=subscription_keyboard(channels),
            )
        except Exception:
            pass

    async def _handle_check(self, bot: Bot, callback: CallbackQuery) -> None:
        channels = await get_channels()
        if not channels:
            await callback.answer("✅ Tekshirish uchun kanallar yo'q.")
            return
        missing = await get_missing_channels(
            bot, callback.from_user.id, channels, force=True
        )
        if missing:
            await callback.answer("❗️ Hali obuna bo'lmagan kanallar bor.", show_alert=True)
            if callback.message is not None:
                try:
                    await callback.message.edit_text(
                        subscription_text(),
                        reply_markup=subscription_keyboard(channels),
                    )
                except Exception:
                    pass
            return
        await callback.answer("✅ Obuna tasdiqlandi!")
        await safe_edit_text(
            callback.message,
            "✅ <b>Obuna tasdiqlandi.</b>\n\nEndi botdan bemalol foydalanishingiz mumkin.",
        )

from __future__ import annotations

import logging
import time
from collections.abc import Iterable

from aiogram import Bot
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.config import load_config
from bot.models import SubscriptionChannel
from bot.utils import esc

logger = logging.getLogger(__name__)

_config = load_config()
_admin_notice_times: dict[int, float] = {}
_ADMIN_NOTICE_INTERVAL = 3600.0
_member_cache: dict[tuple[int, int], tuple[float, bool]] = {}
_MEMBER_CACHE_TTL = 60.0


def subscription_text() -> str:
    return (
        "🔐 <b>Botdan foydalanish uchun obuna bo'ling</b>\n\n"
        "Quyidagi kanallarga a'zo bo'ling, so'ng "
        "<b>✅ Obunani tekshirish</b> tugmasini bosing."
    )


def subscription_keyboard(channels: Iterable[SubscriptionChannel]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for channel in channels:
        link = (channel.invite_link or "").strip()
        if not link.startswith(("http://", "https://")):
            continue
        label = f"📢 {channel.title}"[:64]
        rows.append([InlineKeyboardButton(text=label, url=link)])
    rows.append(
        [InlineKeyboardButton(text="✅ Obunani tekshirish", callback_data="sub:check")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _channel_reference(channel: SubscriptionChannel) -> str | None:
    if channel.chat_id:
        return channel.chat_id
    if channel.username:
        return f"@{channel.username.lstrip('@')}"
    return None


async def _notify_admin_channel_error(
    bot: Bot, channel: SubscriptionChannel, error: str
) -> None:
    now = time.monotonic()
    last = _admin_notice_times.get(channel.id, 0.0)
    if now - last < _ADMIN_NOTICE_INTERVAL:
        return
    _admin_notice_times[channel.id] = now
    text = (
        "⚠️ <b>Obuna tekshiruvida xatolik</b>\n\n"
        f"Kanal: <b>{esc(channel.title)}</b>\n"
        f"Sabab: <code>{esc(error[:300])}</code>\n\n"
        "Bot kanalda admin emas yoki kanal topilmadi. "
        "Tekshiruv vaqtincha o'tkazib yuborildi."
    )
    try:
        await bot.send_message(_config.admin_id, text)
    except Exception:
        pass


async def get_missing_channels(
    bot: Bot,
    user_id: int,
    channels: list[SubscriptionChannel],
    force: bool = False,
) -> list[SubscriptionChannel]:
    missing: list[SubscriptionChannel] = []
    now = time.monotonic()
    if len(_member_cache) > 20000:
        _member_cache.clear()
    for channel in channels:
        if channel.kind != "telegram" or not channel.check_enabled:
            continue
        reference = _channel_reference(channel)
        if not reference:
            continue
        cache_key = (user_id, channel.id)
        if not force:
            cached = _member_cache.get(cache_key)
            if cached is not None and cached[0] > now:
                if not cached[1]:
                    missing.append(channel)
                continue
        try:
            member = await bot.get_chat_member(reference, user_id)
            if member.status in (ChatMemberStatus.LEFT, ChatMemberStatus.KICKED):
                missing.append(channel)
                _member_cache[cache_key] = (now + _MEMBER_CACHE_TTL, False)
            else:
                _member_cache[cache_key] = (now + _MEMBER_CACHE_TTL, True)
        except TelegramBadRequest as exc:
            text = str(exc).lower()
            if "user not found" in text or "participant" in text:
                missing.append(channel)
                _member_cache[cache_key] = (now + _MEMBER_CACHE_TTL, False)
                continue
            if (
                "chat not found" in text
                or "bot is not a member" in text
                or "not enough rights" in text
                or "member list is inaccessible" in text
                or "have no rights" in text
                or "chat_admin_required" in text
            ):
                await _notify_admin_channel_error(bot, channel, str(exc))
                continue
            missing.append(channel)
        except TelegramForbiddenError as exc:
            await _notify_admin_channel_error(bot, channel, str(exc))
        except Exception as exc:
            logger.warning("Subscription check failed for %s: %s", channel.id, exc)
    return missing

from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterable

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.config import load_config
from bot.database import (
    get_sub_version,
    get_user_verified_sub_version,
    has_join_request,
    set_verified_sub_version,
)
from bot.models import Channel
from bot.utils import esc

logger = logging.getLogger(__name__)
_config = load_config()
_admin_notice_times: dict[int, float] = {}
_ADMIN_NOTICE_INTERVAL = 3600.0


def _member_status_value(member) -> str:
    status = getattr(member, "status", "")
    value = getattr(status, "value", status)
    return str(value).lower()


def _is_member(member) -> bool:
    status = _member_status_value(member)
    if status in ("creator", "administrator", "member"):
        return True
    if status == "restricted" and bool(getattr(member, "is_member", False)):
        return True
    return False


def _reference_for_channel(channel: Channel) -> str | int | None:
    if channel.chat_id:
        return channel.chat_id
    url = (channel.url or "").strip()
    if url.startswith("@"):
        return url
    match = re.search(r"t\.me/([^/?#\s]+)", url)
    if match:
        name = match.group(1)
        if name and not name.startswith("+") and name != "joinchat":
            return f"@{name}"
    if url.lstrip("-").isdigit():
        return url
    return None


async def _notify_admin_channel_error(bot: Bot, channel: Channel, error: str) -> None:
    now = time.monotonic()
    last = _admin_notice_times.get(channel.id, 0.0)
    if now - last < _ADMIN_NOTICE_INTERVAL:
        return
    _admin_notice_times[channel.id] = now
    text = (
        "⚠️ <b>Obuna tekshiruvida xatolik</b>\n\n"
        f"Kanal/guruh: <b>{esc(channel.title)}</b>\n"
        f"Sabab: <code>{esc(error[:300])}</code>\n\n"
        "Bot bu joyda admin emas yoki kanal topilmadi. Tekshiruv vaqtincha o‘tkazib yuborildi."
    )
    try:
        await bot.send_message(_config.admin_id, text)
    except Exception as exc:
        logger.debug("Admin subscription notice failed: %s", exc)


async def get_missing_channels(
    bot: Bot,
    user_id: int,
    channels: list[Channel],
    force: bool = False,
) -> list[Channel]:
    # force is kept for compatibility; checks are always live by design.
    _ = force
    sub_version = await get_sub_version()
    verified_version = await get_user_verified_sub_version(user_id)
    missing: list[Channel] = []
    for channel in channels:
        if not channel.check_member:
            if verified_version < sub_version:
                missing.append(channel)
            continue
        reference = _reference_for_channel(channel)
        if reference is None:
            continue
        chat_ref: str | int = int(reference) if str(reference).lstrip("-").isdigit() else str(reference)
        try:
            member = await bot.get_chat_member(chat_ref, user_id)
        except TelegramAPIError as exc:
            message = str(exc).lower()
            skip_markers = (
                "chat not found",
                "bot is not a member",
                "not enough rights",
                "member list is inaccessible",
                "have no rights",
                "chat_admin_required",
                "user not found",
            )
            if any(marker in message for marker in skip_markers):
                if "user not found" not in message:
                    await _notify_admin_channel_error(bot, channel, str(exc))
                continue
            logger.warning("Subscription check API error for channel %s: %s", channel.id, exc)
            continue
        except Exception as exc:
            logger.warning("Subscription check failed for channel %s: %s", channel.id, exc)
            continue
        if _is_member(member):
            continue
        if channel.chat_id and await has_join_request(channel.chat_id, user_id):
            continue
        missing.append(channel)
    return missing


def missing_subscription_text(missing: Iterable[Channel]) -> str:
    missing_list = list(missing)
    has_group = any(channel.chat_type in ("group", "supergroup") for channel in missing_list)
    if has_group:
        return (
            "❌ <b>Siz guruhga obuna bo'lmagansiz!</b>\n\n"
            "Botdan foydalanish uchun quyidagi guruh va kanallarga a'zo bo'ling, "
            "so'ng «✅ Obunani tekshirish» tugmasini bosing:"
        )
    return (
        "❌ <b>Siz kanalga obuna bo'lmagansiz!</b>\n\n"
        "Botdan foydalanish uchun quyidagi kanallarga a'zo bo'ling, "
        "so'ng «✅ Obunani tekshirish» tugmasini bosing:"
    )


def missing_subscription_keyboard(missing: Iterable[Channel]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for channel in missing:
        link = (channel.url or "").strip()
        if not link.startswith(("http://", "https://")):
            continue
        label = f"➕ {channel.title}"[:64]
        rows.append([InlineKeyboardButton(text=label, url=link)])
    rows.append([InlineKeyboardButton(text="✅ Obunani tekshirish", callback_data="check_sub")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


# Backward-compatible names used by older code paths.
def subscription_text(missing: Iterable[Channel] | None = None) -> str:
    if missing is None:
        return (
            "❌ <b>Siz kanalga obuna bo'lmagansiz!</b>\n\n"
            "Botdan foydalanish uchun quyidagi kanallarga a'zo bo'ling, "
            "so'ng «✅ Obunani tekshirish» tugmasini bosing:"
        )
    return missing_subscription_text(missing)


def subscription_keyboard(channels: Iterable[Channel]) -> InlineKeyboardMarkup:
    return missing_subscription_keyboard(channels)


async def verify_subscription(bot: Bot, user_id: int, channels: list[Channel]) -> list[Channel]:
    missing = await get_missing_channels(bot, user_id, channels, force=True)
    if not missing:
        sub_version = await get_sub_version()
        await set_verified_sub_version(user_id, sub_version)
    return missing

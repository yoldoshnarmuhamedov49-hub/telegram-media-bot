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
    update_channel_chat_id,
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
    return str(value).strip().lower()


def _is_member(member) -> bool:
    status = _member_status_value(member)
    if status in ("creator", "administrator", "member"):
        return True
    if status == "restricted" and bool(getattr(member, "is_member", False)):
        return True
    return False


def _is_bot_admin_member(member) -> bool:
    return _member_status_value(member) in ("creator", "administrator")


def channel_reference(channel: Channel) -> str | None:
    chat_id = str(channel.chat_id or "").strip()
    if chat_id:
        return chat_id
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


def _reference_for_channel(channel: Channel) -> str | None:
    return channel_reference(channel)


def _is_checkable_channel(channel: Channel) -> bool:
    if channel.check_member:
        return True
    if channel.chat_type in ("channel", "group", "supergroup"):
        return True
    return bool(str(channel.chat_id or "").strip())


def _chat_ref_value(reference: str) -> str | int:
    value = str(reference).strip()
    if value.lstrip("-").isdigit():
        return int(value)
    return value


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


def _is_skip_error(exc: Exception) -> bool:
    message = str(exc).lower()
    markers = (
        "chat not found",
        "bot is not a member",
        "bot is not a member of the channel",
        "not enough rights",
        "member list is inaccessible",
        "have no rights",
        "chat_admin_required",
        "user not found",
        "bot was kicked",
        "bot is kicked",
    )
    return any(marker in message for marker in markers)


async def _resolve_channel_chat_ref(bot: Bot, channel: Channel) -> str | int | None:
    reference = channel_reference(channel)
    if reference is None:
        return None
    reference = str(reference).strip()
    if reference.lstrip("-").isdigit():
        return int(reference)
    if reference.startswith("@"):
        try:
            chat = await bot.get_chat(reference)
        except TelegramAPIError as exc:
            await _notify_admin_channel_error(bot, channel, str(exc))
            return None
        except Exception as exc:
            logger.warning("Channel resolve failed for %s: %s", channel.id, exc)
            return None
        resolved_id = str(chat.id)
        chat_type = str(getattr(chat, "type", "") or channel.chat_type or "channel")
        username = getattr(chat, "username", None)
        url = f"https://t.me/{username}" if username else channel.url
        try:
            await update_channel_chat_id(channel.id, resolved_id, chat_type, url)
            channel.chat_id = resolved_id
            channel.chat_type = chat_type
            if url:
                channel.url = url
        except Exception as exc:
            logger.debug("Channel chat_id save failed for %s: %s", channel.id, exc)
        return int(resolved_id)
    return reference


async def _missing_checked_channels(
    bot: Bot,
    user_id: int,
    channels: list[Channel],
) -> list[Channel]:
    missing: list[Channel] = []
    for channel in channels:
        if not _is_checkable_channel(channel):
            continue
        if channel_reference(channel) is None:
            logger.warning("Subscription channel %s has no resolvable chat reference", channel.id)
            missing.append(channel)
            continue
        chat_ref = await _resolve_channel_chat_ref(bot, channel)
        if chat_ref is None:
            missing.append(channel)
            continue
        try:
            member = await bot.get_chat_member(chat_ref, int(user_id))
        except TelegramAPIError as exc:
            logger.warning("Subscription check API error for channel %s: %s", channel.id, exc)
            await _notify_admin_channel_error(bot, channel, str(exc))
            missing.append(channel)
            continue
        except Exception as exc:
            logger.warning("Subscription check failed for channel %s: %s", channel.id, exc)
            missing.append(channel)
            continue
        if _is_member(member):
            continue
        if channel.chat_id and await has_join_request(str(channel.chat_id).strip(), int(user_id)):
            continue
        if isinstance(chat_ref, int) and await has_join_request(str(chat_ref), int(user_id)):
            continue
        missing.append(channel)
    return missing


def _external_missing(
    channels: list[Channel],
    verified_version: int,
    sub_version: int,
) -> list[Channel]:
    if verified_version >= sub_version:
        return []
    return [channel for channel in channels if not _is_checkable_channel(channel)]


def _ordered_missing(channels: list[Channel], missing_ids: set[int]) -> list[Channel]:
    return [channel for channel in channels if channel.id in missing_ids]


async def get_missing_channels(
    bot: Bot,
    user_id: int,
    channels: list[Channel],
    force: bool = False,
) -> list[Channel]:
    _ = force
    checked_missing = await _missing_checked_channels(bot, int(user_id), channels)
    sub_version = await get_sub_version()
    verified_version = await get_user_verified_sub_version(int(user_id))
    external_missing = _external_missing(channels, verified_version, sub_version)
    missing_ids = {channel.id for channel in checked_missing}
    missing_ids.update(channel.id for channel in external_missing)
    return _ordered_missing(channels, missing_ids)


async def bot_is_admin_for_channel(bot: Bot, channel: Channel) -> bool | None:
    if not _is_checkable_channel(channel):
        return None
    chat_ref = await _resolve_channel_chat_ref(bot, channel)
    if chat_ref is None:
        return False
    try:
        member = await bot.get_chat_member(chat_ref, bot.id)
    except Exception as exc:
        logger.debug("Bot admin status check failed for channel %s: %s", channel.id, exc)
        return False
    return _is_bot_admin_member(member)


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
    checked_missing = await _missing_checked_channels(bot, int(user_id), channels)
    if not checked_missing:
        sub_version = await get_sub_version()
        await set_verified_sub_version(int(user_id), sub_version)
        return []
    sub_version = await get_sub_version()
    verified_version = await get_user_verified_sub_version(int(user_id))
    external_missing = _external_missing(channels, verified_version, sub_version)
    missing_ids = {channel.id for channel in checked_missing}
    missing_ids.update(channel.id for channel in external_missing)
    return _ordered_missing(channels, missing_ids)

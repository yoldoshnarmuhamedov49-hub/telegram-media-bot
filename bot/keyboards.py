from __future__ import annotations

from collections.abc import Iterable

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.constants import SEARCH_PAGE_SIZE
from bot.models import SubscriptionChannel


def music_page_keyboard(session_id: str, page: int, total_results: int) -> InlineKeyboardMarkup:
    start = page * SEARCH_PAGE_SIZE
    count = max(0, min(SEARCH_PAGE_SIZE, total_results - start))
    rows: list[list[InlineKeyboardButton]] = []
    first_row = [
        InlineKeyboardButton(
            text=str(local + 1),
            callback_data=f"m:s:{session_id}:{page}:{local}",
        )
        for local in range(min(5, count))
    ]
    if first_row:
        rows.append(first_row)
    second_row = [
        InlineKeyboardButton(
            text=str(local + 1),
            callback_data=f"m:s:{session_id}:{page}:{local}",
        )
        for local in range(5, count)
    ]
    if second_row:
        rows.append(second_row)
    has_previous = page > 0
    has_next = start + SEARCH_PAGE_SIZE < total_results
    rows.append(
        [
            InlineKeyboardButton(
                text="⬅️",
                callback_data=f"m:p:{session_id}:{page - 1}" if has_previous else "m:n",
            ),
            InlineKeyboardButton(text="❌", callback_data=f"m:x:{session_id}"),
            InlineKeyboardButton(
                text="➡️",
                callback_data=f"m:p:{session_id}:{page + 1}" if has_next else "m:n",
            ),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def download_menu_keyboard(session_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📱 Video yuklash (720p HD) 📥",
                    callback_data=f"d:v:{session_id}:720",
                )
            ],
            [
                InlineKeyboardButton(
                    text="📱 Video yuklash (360p) 📥",
                    callback_data=f"d:v:{session_id}:360",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🎧 MP3 (Audio) yuklash",
                    callback_data=f"d:a:{session_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🎵 Qo'shiqni topish (Shazam)",
                    callback_data=f"d:s:{session_id}",
                )
            ],
        ]
    )


def video_actions_keyboard(session_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🎵 Qo'shiqni topish (Shazam)",
                    callback_data=f"v:s:{session_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🎧 Videodagi ovoz (MP3)",
                    callback_data=f"v:a:{session_id}",
                )
            ],
        ]
    )


def admin_panel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📊 Statistika", callback_data="adm:stats")],
            [InlineKeyboardButton(text="📢 Hammaga xabar (Rassilka)", callback_data="adm:bc")],
            [InlineKeyboardButton(text="🔐 Majburiy obunalar", callback_data="adm:subs")],
            [InlineKeyboardButton(text="📌 Reklama imzosi", callback_data="adm:sign")],
            [InlineKeyboardButton(text="🍪 Cookies.txt yangilash", callback_data="adm:cookies")],
            [InlineKeyboardButton(text="💾 Baza zahirasi (Backup)", callback_data="adm:backup")],
        ]
    )


def back_to_admin_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Admin panel", callback_data="adm:home")]
        ]
    )


def broadcast_type_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📄 Nusxa qilib yuborish (copy)",
                    callback_data="adm:bc:copy",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔁 Forward qilib yuborish",
                    callback_data="adm:bc:fwd",
                )
            ],
            [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="adm:bc:cancel")],
        ]
    )


def broadcast_buttons_prompt_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="⏭ Tugmasiz davom etish",
                    callback_data="adm:bc:nobtn",
                )
            ],
            [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="adm:bc:cancel")],
        ]
    )


def broadcast_preview_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✅ Yuborish", callback_data="adm:bc:go")],
            [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="adm:bc:cancel")],
        ]
    )


def subscription_manage_keyboard(channels: Iterable[SubscriptionChannel]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for channel in channels:
        icon = "📢" if channel.kind == "telegram" else "🔗"
        label = f"🗑 {icon} {channel.title}"[:64]
        rows.append(
            [
                InlineKeyboardButton(
                    text=label,
                    callback_data=f"adm:sub:del:{channel.id}",
                )
            ]
        )
    rows.append([InlineKeyboardButton(text="➕ Kanal qo'shish", callback_data="adm:sub:add")])
    rows.append([InlineKeyboardButton(text="⬅️ Admin panel", callback_data="adm:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def subscription_type_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📢 Telegram kanal (tekshiruvli)",
                    callback_data="adm:sub:add:tg",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔗 Havolali homiy tugma (tekshiruvsiz)",
                    callback_data="adm:sub:add:link",
                )
            ],
            [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="adm:subs")],
        ]
    )


def signature_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✏️ O'rnatish", callback_data="adm:sign:set")],
            [InlineKeyboardButton(text="🗑 O'chirish", callback_data="adm:sign:clear")],
            [InlineKeyboardButton(text="⬅️ Admin panel", callback_data="adm:home")],
        ]
    )


def cookies_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📤 Yangilash", callback_data="adm:cookies:up")],
            [InlineKeyboardButton(text="⬅️ Admin panel", callback_data="adm:home")],
        ]
    )


def cancel_to_admin_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="adm:home")]
        ]
    )

from __future__ import annotations

from collections.abc import Iterable

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from bot.constants import ADMIN_TEXT_AUTO_OFF, ADMIN_TEXT_AUTO_ON, SEARCH_PAGE_SIZE
from bot.models import Channel, KnownChat


def music_page_keyboard(session_id: str, page: int, total_results: int) -> InlineKeyboardMarkup:
    start = page * SEARCH_PAGE_SIZE
    count = max(0, min(SEARCH_PAGE_SIZE, total_results - start))
    rows: list[list[InlineKeyboardButton]] = []
    first_row = [
        InlineKeyboardButton(
            text=str(local + 1),
            callback_data=f"m:s:{session_id}:{local + 1}",
        )
        for local in range(min(5, count))
    ]
    if first_row:
        rows.append(first_row)
    second_row = [
        InlineKeyboardButton(
            text=str(local + 1),
            callback_data=f"m:s:{session_id}:{local + 1}",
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


def admin_reply_keyboard(auto_on: bool = False) -> ReplyKeyboardMarkup:
    auto_text = ADMIN_TEXT_AUTO_ON if auto_on else ADMIN_TEXT_AUTO_OFF
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text="📢 Hammaga xabar"),
                KeyboardButton(text=auto_text),
            ],
            [
                KeyboardButton(text="⚙️ Admin Panel"),
                KeyboardButton(text="📊 Statistika"),
            ],
        ],
        resize_keyboard=True,
        one_time_keyboard=False,
    )


def admin_panel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📊 Statistika", callback_data="adm:stats")],
            [InlineKeyboardButton(text="📢 Hammaga xabar (Rassilka)", callback_data="adm:bc")],
            [InlineKeyboardButton(text="🔐 Majburiy obuna", callback_data="adm:subs")],
            [InlineKeyboardButton(text="⏰ Soatlik reklama", callback_data="adm:promo")],
            [InlineKeyboardButton(text="📌 Reklama imzosi (Caption)", callback_data="adm:sign")],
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


def promo_keyboard(enabled: bool) -> InlineKeyboardMarkup:
    toggle_text = "🔴 Soatlik reklama: ON" if enabled else "🟢 Soatlik reklama: OFF"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=toggle_text, callback_data="adm:promo:toggle")],
            [InlineKeyboardButton(text="🧪 Hozir sinab yuborish", callback_data="adm:promo:test")],
            [InlineKeyboardButton(text="⬅️ Admin panel", callback_data="adm:home")],
        ]
    )


def subscription_manage_keyboard(
    channels: Iterable[Channel],
    known_chats: Iterable[KnownChat] | None = None,
    already_added_chat_ids: set[str] | None = None,
) -> InlineKeyboardMarkup:
    added = already_added_chat_ids or set()
    rows: list[list[InlineKeyboardButton]] = []
    for channel in channels:
        label = f"🗑 {channel.title}"[:64]
        rows.append(
            [
                InlineKeyboardButton(
                    text=label,
                    callback_data=f"adm:del_ch:{channel.id}",
                )
            ]
        )
    if known_chats:
        for known in known_chats:
            if known.chat_id in added:
                continue
            label = f"➕ {known.title}"[:64]
            rows.append(
                [
                    InlineKeyboardButton(
                        text=label,
                        callback_data=f"adm:known:add:{known.chat_id}",
                    )
                ]
            )
    rows.append([InlineKeyboardButton(text="🗑 Barchasini tozalash", callback_data="adm:del_all")])
    rows.append([InlineKeyboardButton(text="➕ Kanal / Guruh qo'shish", callback_data="adm:sub:add:tg")])
    rows.append([InlineKeyboardButton(text="➕ Link qo'shish", callback_data="adm:sub:add:link")])
    rows.append([InlineKeyboardButton(text="⬅️ Admin panel", callback_data="adm:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def subscription_type_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📢 Telegram kanal/guruh (tekshiruvli)",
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


def promo_test_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📩 Murojaat qilish", url="https://t.me/THE_VENOX")]
        ]
    )

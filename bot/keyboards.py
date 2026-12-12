from __future__ import annotations

from collections.abc import Iterable

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from bot.constants import (
    ADMIN_TEXT_AUTO_OFF,
    ADMIN_TEXT_AUTO_ON,
    AI_PRICE_UZS,
    SEARCH_PAGE_SIZE,
)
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
            [InlineKeyboardButton(text="🤖 AI", callback_data="adm:ai")],
            [
                InlineKeyboardButton(text="🔎 Search ON/OFF", callback_data="adm:search_toggle"),
                InlineKeyboardButton(text="🎧 Recognition ON/OFF", callback_data="adm:rec_toggle"),
            ],
            [
                InlineKeyboardButton(text="📈 AI usage", callback_data="adm:ai_stats"),
                InlineKeyboardButton(text="🧹 Cache tozalash", callback_data="adm:clear_cache"),
            ],
            [InlineKeyboardButton(text="💳 AI to'lovlar", callback_data="adm:ai_payments")],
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


def user_main_reply_keyboard(include_admin: bool = False) -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="🎵 MUSIC SEARCH")],
        [KeyboardButton(text="🤖 AI MUSIC ASSISTANT"), KeyboardButton(text="✨ AI RECOMMENDATIONS")],
        [KeyboardButton(text="🎧 AUDIO RECOGNITION"), KeyboardButton(text="📀 AI PLAYLIST CREATOR")],
        [KeyboardButton(text="❤️ FAVORITES"), KeyboardButton(text="🕘 SEARCH HISTORY")],
        [KeyboardButton(text="📱 MINI APP")],
        [KeyboardButton(text="⚙️ SETTINGS")],
    ]
    if include_admin:
        rows.append([KeyboardButton(text="⚙️ Admin Panel"), KeyboardButton(text="📊 Statistika")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, one_time_keyboard=False)


def ai_mood_keyboard(mode: str = "recommend") -> InlineKeyboardMarkup:
    prefix = "pl" if mode == "playlist" else "ai"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🔥 Energetic", callback_data=f"{prefix}:mood:energetic"),
                InlineKeyboardButton(text="🌙 Relax", callback_data=f"{prefix}:mood:relax"),
            ],
            [
                InlineKeyboardButton(text="❤️ Romantic", callback_data=f"{prefix}:mood:romantic"),
                InlineKeyboardButton(text="🎮 Gaming", callback_data=f"{prefix}:mood:gaming"),
            ],
            [
                InlineKeyboardButton(text="🚗 Driving", callback_data=f"{prefix}:mood:driving"),
                InlineKeyboardButton(text="🎧 Random", callback_data=f"{prefix}:mood:random"),
            ],
        ]
    )


def playlist_controls_keyboard(playlist_id: int, position: int, total: int) -> InlineKeyboardMarkup:
    safe_position = max(1, min(int(position or 1), max(1, int(total or 1))))
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="▶️ Play/Open", callback_data=f"pl:open:{playlist_id}:{safe_position}"),
            ],
            [
                InlineKeyboardButton(text="⬅️ Prev", callback_data=f"pl:prev:{playlist_id}:{safe_position}"),
                InlineKeyboardButton(text="➡️ Next", callback_data=f"pl:next:{playlist_id}:{safe_position}"),
            ],
            [
                InlineKeyboardButton(text="🔀 Shuffle", callback_data=f"pl:shuffle:{playlist_id}"),
                InlineKeyboardButton(text="🗑 Remove", callback_data=f"pl:remove:{playlist_id}:{safe_position}"),
            ],
            [
                InlineKeyboardButton(text="💾 Save", callback_data=f"pl:save:{playlist_id}"),
                InlineKeyboardButton(text="📤 Share", callback_data=f"pl:share:{playlist_id}"),
            ],
        ]
    )


def favorites_keyboard(favorite_ids: list[int]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for index, favorite_id in enumerate(favorite_ids[:10], start=1):
        rows.append(
            [InlineKeyboardButton(text=f"▶️ {index}", callback_data=f"fav:play:{favorite_id}")]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else InlineKeyboardMarkup(inline_keyboard=[])


def ai_paywall_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"🧾 Chek yuborish ({AI_PRICE_UZS} so'm)",
                    callback_data="ai:pay:send",
                )
            ]
        ]
    )


def user_settings_keyboard(language: str = "") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🇺🇿 O‘zbek", callback_data="set:lang:uz"),
                InlineKeyboardButton(text="🇷🇺 Русский", callback_data="set:lang:ru"),
                InlineKeyboardButton(text="🇬🇧 English", callback_data="set:lang:en"),
            ],
            [InlineKeyboardButton(text="🧹 Tarixni tozalash", callback_data="set:clear_history")],
        ]
    )

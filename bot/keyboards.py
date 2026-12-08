"""Inline klaviatura yordamchilari."""
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def music_keyboard(sid: str, page: int, pages: int) -> InlineKeyboardMarkup:
    def btns(nums: list) -> list:
        return [
            [
                InlineKeyboardButton(str(n), callback_data="m:s:" + sid + ":" + str(n))
                for n in nums
            ]
        ]

    keyboard: list = [
        btns([1, 2, 3, 4, 5]),
        btns([6, 7, 8, 9, 10]),
        [
            InlineKeyboardButton("\u2b05\ufe0f", callback_data="m:s:" + sid + ":p"),
            InlineKeyboardButton("\u274c", callback_data="m:s:" + sid + ":x"),
            InlineKeyboardButton("\u27a1\ufe0f", callback_data="m:s:" + sid + ":n"),
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


def youtube_keyboard(sid: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    "\U0001F4F1 Video yuklash (720p HD) \U0001F4E5",
                    callback_data="dl:y:" + sid + ":720",
                )
            ],
            [
                InlineKeyboardButton(
                    "\U0001F4F1 Video yuklash (360p) \U0001F4E5",
                    callback_data="dl:y:" + sid + ":360",
                )
            ],
            [
                InlineKeyboardButton(
                    "\U0001F3B7 MP3 (Audio) yuklash",
                    callback_data="dl:y:" + sid + ":mp3",
                )
            ],
            [
                InlineKeyboardButton(
                    "\U0001F3B5 Qo'shiqni topish (Shazam)",
                    callback_data="dl:y:" + sid + ":sh",
                )
            ],
        ]
    )


def media_actions_keyboard(file_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    "\U0001F3B5 Qo'shiqni topish (Shazam)",
                    callback_data="sh:" + file_id,
                ),
                InlineKeyboardButton(
                    "\U0001F3B7 Videodagi ovoz (MP3)",
                    callback_data="aud:" + file_id,
                ),
            ]
        ]
    )


def admin_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton("\U0001F4CA Statistika", callback_data="adm:stats")],
            [
                InlineKeyboardButton(
                    "\U0001F4E2 Reklama / Xabar", callback_data="adm:ad"
                )
            ],
            [
                InlineKeyboardButton(
                    "\U0001F510 Majburiy kanallar", callback_data="adm:ch"
                )
            ],
            [
                InlineKeyboardButton(
                    "\U0001F4CC Reklama imzosi", callback_data="adm:cap"
                )
            ],
            [
                InlineKeyboardButton(
                    "\U0001F36E Cookies.txt", callback_data="adm:ck"
                )
            ],
            [
                InlineKeyboardButton(
                    "\U0001F4BE Baza backup", callback_data="adm:bk"
                )
            ],
        ]
    )


def admin_channels_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    "\u2795 Kanal qo'shish", callback_data="adm:chadd"
                )
            ],
            [
                InlineKeyboardButton(
                    "\U0001F4CB Kanallar ro'yxati", callback_data="adm:chlist"
                )
            ],
        ]
    )

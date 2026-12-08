from __future__ import annotations

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.config import load_config
from bot.utils import esc

router = Router(name="start")
_config = load_config()


def _start_text(name: str) -> str:
    return (
        f"👋 Assalomu alaykum, <b>{esc(name)}</b>!\n\n"
        "🎵 <b>Melody Music Station</b> — musiqa qidirish, media yuklash va Shazam boti.\n\n"
        "Menga:\n"
        "• qo'shiq nomi yoki ijrochi yuboring — ro'yxatdan tanlang;\n"
        "• YouTube, Instagram, TikTok, Pinterest yoki Telegram Stories havolasini "
        "yuboring — yuklab beraman;\n"
        "• video, ovozli xabar yoki dumaloq video yuboring — qo'shiqni topaman.\n\n"
        "Boshlash uchun qo'shiq nomini yozing 👇"
    )


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    name = message.from_user.first_name if message.from_user else "do'stim"
    markup = None
    if message.from_user and message.from_user.id == _config.admin_id:
        markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🛠 Admin panel", callback_data="adm:home")]
            ]
        )
    await message.answer(_start_text(name), reply_markup=markup)


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(
        "ℹ️ <b>Yordam</b>\n\n"
        "🎵 <b>Musiqa qidirish:</b> qo'shiq nomi yoki ijrochi nomini yozing.\n"
        "📥 <b>Media yuklash:</b> YouTube, Instagram, TikTok, Pinterest yoki "
        "Telegram Stories havolasini yuboring.\n"
        "🎤 <b>Shazam:</b> video, ovozli xabar, audio yoki dumaloq video yuboring.\n\n"
        "Savollar bo'lsa, administratorga murojaat qiling."
    )

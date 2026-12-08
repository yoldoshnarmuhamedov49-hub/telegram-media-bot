from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

router = Router(name="fallback")


@router.message(Command("admin"))
async def admin_denied(message: Message) -> None:
    if message.chat.type == "private":
        await message.answer("⛔️ Bu buyruq faqat administrator uchun.")


@router.message()
async def message_unknown(message: Message) -> None:
    if message.chat.type != "private":
        return
    if message.text and message.text.startswith("/"):
        await message.answer("❌ Noma'lum buyruq. /help buyrug'ini yuboring.")
        return
    await message.answer(
        "❌ Bu xabar turi qo'llab-quvvatlanmaydi.\n\n"
        "Qo'shiq nomi, havola yoki audio/video yuboring."
    )


@router.callback_query(F.data.startswith("adm:"))
async def admin_callback_denied(callback: CallbackQuery) -> None:
    await callback.answer("⛔️ Ruxsat yo'q.", show_alert=True)


@router.callback_query()
async def callback_unknown(callback: CallbackQuery) -> None:
    await callback.answer("❌ Amal eskirgan yoki noma'lum.", show_alert=True)

from aiogram import Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from bot.client import bot

router = Router()

START_TEXT = (
    "Assalomu alaykum!\n\n"
    "Media yuklayish, Shazam va musiqa qidirish boti.\n\n"
    "Botdan foydalanish:\n"
    "1) YouTube yoki boshqa platforma havolasi yuboring.\n"
    "2) Oddiy qidiruv matni yuboring.\n\n"
    "Buyruqlar:\n"
    "/start - botni ishga tushirish\n"
    "/help - yordam\n"
    "/ping - bot ishlayapti"
)

HELP_TEXT = (
    "Yordam:\n"
    "/start - botni ishga tushirish\n"
    "/help - yordam\n"
    "/ping - bot ishlayapti\n\n"
    "Foydalanuvchi:\n"
    "- YouTube, Instagram, TikTok, Pinterest havolasi yuboring.\n"
    "- Qo'shiq nomini yozib izlang.\n"
    "- Yuklangan videodagi qo'shiqni Shazam bilan toping."
)


@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(START_TEXT, disable_web_page_preview=True)


@router.message(Command("help"))
async def cmd_help(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(HELP_TEXT, disable_web_page_preview=True)


@router.message(Command("ping"))
async def cmd_ping(message: Message, state: FSMContext) -> None:
    await state.clear()
    me = await bot.get_me()
    await message.answer("Pong! @" + str(me.username))

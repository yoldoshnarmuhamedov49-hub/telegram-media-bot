from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from bot import database as db
from bot.client import bot
from bot.middlewares.subscription import is_subscribed, send_subscription_prompt
from bot.services.telegram_service import delete_message

router = Router()


@router.callback_query(F.data == "sub:check")
async def subscription_check_handler(query: CallbackQuery) -> None:
    await query.answer()
    user_id = query.from_user.id
    ok = await is_subscribed(bot, user_id)
    if ok:
        await bot.send_message(chat_id=user_id, text="\u2705 Obunani muvaffaqyddir!")
    else:
        await send_subscription_prompt(bot, user_id)

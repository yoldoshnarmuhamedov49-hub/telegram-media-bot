from aiogram import Bot
from aiogram.dispatcher.middlewares.base import BaseMiddleware
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Update

from bot import config, database as db


async def is_subscribed(bot: Bot, user_id) -> bool:
    async with db.AsyncSessionLocal() as session:
        user = await db.get_user(session, user_id)
        channels = await db.get_all_channels(session)
    if user is None or not user.is_active:
        return False
    for channel in channels:
        if channel.is_active and channel.type == "telegram":
            try:
                member = await bot.get_chat_member(chat_id=channel.chat_id, user_id=user_id)
            except Exception:
                return False
            status = getattr(member, "status", None)
            if status not in ("member", "creator", "administrator"):
                return False
    return True


async def send_subscription_prompt(bot: Bot, user_id) -> None:
    try:
        async with db.AsyncSessionLocal() as session:
            channels = await db.get_all_channels(session)
        buttons = []
        for channel in channels:
            if channel.is_active and channel.type == "telegram" and channel.invite_link:
                buttons.append(
                    [
                        InlineKeyboardButton(
                            text=channel.title, url=channel.invite_link
                        )
                    ]
                )
        if not buttons:
            return
        buttons.append(
            [
                InlineKeyboardButton(
                    text="\u2705 Obunani tekshirish", callback_data="sub:check"
                )
            ]
        )
        await bot.send_message(
            chat_id=user_id,
            text="\U0001F510 Botdan foydalanish uchun quyidagi kanalarga a'zosingiz kerak.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        )
    except Exception:
        pass


class SubscriptionMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        bot = data.get("bot")
        if isinstance(event, Update) and event.message is not None:
            message = event.message
            text = message.text or ""
            if not text.startswith("/"):
                user_id = message.from_user.id if message.from_user else None
                if user_id is not None and user_id != config.ADMIN_ID:
                    allowed = await is_subscribed(bot, user_id)
                    if not allowed:
                        await send_subscription_prompt(bot, user_id)
                        return None
        return await handler(event, **data)

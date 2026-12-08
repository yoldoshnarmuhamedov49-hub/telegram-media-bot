from aiogram.dispatcher.middlewares.base import BaseMiddleware
from aiogram.types import CallbackQuery, Message, Update

from bot import config


class AdminFilterMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        if isinstance(event, Update):
            callback = event.callback_query
            if callback is not None and callback.data and callback.data.startswith("adm:"):
                if callback.from_user.id != config.ADMIN_ID:
                    return None
            message = event.message
            if message is not None and message.text and message.text.startswith("/admin"):
                if message.from_user.id != config.ADMIN_ID:
                    return None
        elif isinstance(event, CallbackQuery):
            if event.data and event.data.startswith("adm:"):
                if event.from_user.id != config.ADMIN_ID:
                    return None
        elif isinstance(event, Message):
            if event.text and event.text.startswith("/admin"):
                if event.from_user.id != config.ADMIN_ID:
                    return None
        return await handler(event, **data)

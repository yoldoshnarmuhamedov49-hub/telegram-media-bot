from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from bot import config
from bot.middlewares import AdminFilterMiddleware, SubscriptionMiddleware

bot = Bot(
    token=config.BOT_TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML),
)
dp = Dispatcher(storage=MemoryStorage())


def create_dispatcher() -> Dispatcher:
    from bot.handlers import admin, media, music, start, subscription

    dp.include_router(start.router)
    dp.include_router(music.router)
    dp.include_router(media.router)
    dp.include_router(admin.router)
    dp.include_router(subscription.router)

    dp.message.middleware(SubscriptionMiddleware())
    dp.message.middleware(AdminFilterMiddleware())
    dp.callback_query.middleware(AdminFilterMiddleware())

    return dp

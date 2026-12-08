from aiogram import Router

start_router = Router()
music_router = Router()
media_router = Router()
admin_router = Router()
subscription_router = Router()

__all__ = [
    "start_router",
    "music_router",
    "media_router",
    "admin_router",
    "subscription_router",
]

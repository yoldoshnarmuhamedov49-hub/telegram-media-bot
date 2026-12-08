import os

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup, Message


WAIT_EMOJI = "\u23f3"


async def send_wait_message(
    bot: Bot, chat_id, text: str = WAIT_EMOJI, reply_to_message_id=None
) -> Message:
    return await bot.send_message(
        chat_id=chat_id,
        text=text,
        reply_to_message_id=reply_to_message_id,
    )


async def delete_message(bot: Bot, chat_id, message_id) -> None:
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception:
        pass


async def download_file_to_path(bot: Bot, file_id, tmp_dir: str) -> str:
    os.makedirs(tmp_dir, exist_ok=True)
    destination = os.path.join(tmp_dir, "media.bin")
    await bot.download_file(file_id, destination)
    return destination

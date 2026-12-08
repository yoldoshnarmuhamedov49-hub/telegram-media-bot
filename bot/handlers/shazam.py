from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.types import Message

from bot.constants import MAX_BOT_DOWNLOAD
from bot.database import record_download
from bot.services import downloader, shazam
from bot.services.music_ui import send_music_results
from bot.utils import esc, safe_delete

logger = logging.getLogger(__name__)
router = Router(name="shazam")

MEDIA_FILTER = (
    F.video
    | F.voice
    | F.audio
    | F.video_note
    | F.animation
    | (
        F.document
        & (
            F.document.mime_type.startswith("audio/")
            | F.document.mime_type.startswith("video/")
        )
    )
)


@router.message(StateFilter(None), F.chat.type == "private", MEDIA_FILTER)
async def shazam_media(message: Message, bot: Bot) -> None:
    media = (
        message.video
        or message.voice
        or message.audio
        or message.video_note
        or message.animation
        or message.document
    )
    if media is None:
        return
    file_size = getattr(media, "file_size", None) or 0
    if file_size > MAX_BOT_DOWNLOAD:
        await message.reply(
            "❌ Fayl 20 MB dan katta. Telegram botlari bunday faylni yuklab ololmaydi.\n"
            "Qisqaroq video yoki audio yuboring."
        )
        return
    wait_message = await message.reply("⏳")
    try:
        with tempfile.TemporaryDirectory(prefix="melody-shazam-media-") as directory:
            source = Path(directory) / "source.bin"
            await bot.download(media, destination=source)
            recognized = await shazam.recognize_file(source, directory)
            await record_download("shazam")
            if not recognized:
                await message.answer(
                    "❌ Qo'shiq aniqlanmadi. Boshqa video yoki audio bilan urinib ko'ring."
                )
                return
            query = f"{recognized.get('artist') or ''} {recognized.get('title') or ''}".strip()
            results = await downloader.search_music(query)
            if not results and recognized.get("title"):
                results = await downloader.search_music(str(recognized["title"]))
            if not results:
                await message.answer(
                    f"🎵 <b>Topildi:</b> {esc(recognized.get('artist') or '')} - {esc(recognized.get('title') or '')}\n\n"
                    "❌ Musiqa ro'yxatini shakllantirib bo'lmadi."
                )
                return
            await send_music_results(
                bot=bot,
                chat_id=message.chat.id,
                user_id=message.from_user.id,
                query=query,
                results=results,
                source="shazam",
                recognized=recognized,
            )
    except Exception as exc:
        logger.exception("Shazam media handling failed: %s", exc)
        await message.answer(
            "❌ Faylni qayta ishlashda xatolik yuz berdi. "
            "Fayl hajmi 20 MB dan kichik bo'lishi kerak."
        )
    finally:
        await safe_delete(wait_message)

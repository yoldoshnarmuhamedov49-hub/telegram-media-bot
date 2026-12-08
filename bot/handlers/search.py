from __future__ import annotations

import logging
import tempfile

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import StateFilter
from aiogram.types import CallbackQuery, FSInputFile, Message

from bot.constants import (
    SEARCH_PAGE_SIZE,
    SETTING_SIGNATURE,
    STAT_DOWNLOADS,
    STAT_SEARCHES,
)
from bot.database import (
    delete_audio_cache,
    get_audio_cache,
    get_setting,
    increment_stat,
    save_audio_cache,
)
from bot.keyboards import music_page_keyboard
from bot.services import downloader
from bot.services.music_ui import render_music_page, send_music_results
from bot.services.sessions import get_owned_session, set_music_page
from bot.utils import extract_url, make_caption, safe_delete

logger = logging.getLogger(__name__)
router = Router(name="search")


@router.message(StateFilter(None), F.text, ~F.text.startswith("/"))
async def search_message(message: Message, bot: Bot) -> None:
    text = (message.text or "").strip()
    if not text:
        return
    if extract_url(text):
        return
    query = text[:300]
    wait_message = await message.reply("⏳")
    try:
        results = await downloader.search(query)
        if not results:
            await message.answer(
                "❌ Hech narsa topilmadi. Boshqacha nom yozib ko'ring yoki havola yuboring."
            )
            return
        await send_music_results(
            bot=bot,
            chat_id=message.chat.id,
            user_id=message.from_user.id,
            query=query,
            results=results,
        )
        await increment_stat(STAT_SEARCHES)
    except Exception as exc:
        logger.exception("Search message failed: %s", exc)
        await message.answer("❌ Qidiruvda xatolik yuz berdi. Birozdan so'ng qayta urinib ko'ring.")
    finally:
        await safe_delete(wait_message)


async def _send_track(bot: Bot, chat_id: int, result: dict) -> None:
    signature = await get_setting(SETTING_SIGNATURE)
    cached = await get_audio_cache(str(result["id"]))
    if cached is not None:
        try:
            await bot.send_audio(
                chat_id=chat_id,
                audio=cached.file_id,
                caption=make_caption(None, signature),
            )
            await increment_stat(STAT_DOWNLOADS)
            return
        except TelegramBadRequest as exc:
            logger.warning("Cached track send failed: %s", exc)
            await delete_audio_cache(str(result["id"]))

    with tempfile.TemporaryDirectory(prefix="melody-audio-") as directory:
        path, info = await downloader.download_audio(str(result["url"]), directory)
        title = str(info.get("title") or result.get("title") or "Audio")[:64]
        performer = str(info.get("uploader") or result.get("performer") or "")[:64]
        duration_value = info.get("duration") or result.get("duration") or 0
        try:
            duration = int(duration_value)
        except (TypeError, ValueError):
            duration = 0
        thumbnail_url = result.get("thumbnail") or info.get("thumbnail")
        thumbnail = await downloader.prepare_thumbnail(thumbnail_url, directory)
        sent = await bot.send_audio(
            chat_id=chat_id,
            audio=FSInputFile(path),
            title=title,
            performer=performer or None,
            duration=duration or None,
            thumbnail=FSInputFile(thumbnail) if thumbnail else None,
            caption=make_caption(None, signature),
        )
        if sent.audio is not None:
            await save_audio_cache(
                track_id=str(result["id"]),
                file_id=sent.audio.file_id,
                title=title,
                performer=performer,
                duration=duration or None,
            )
        await increment_stat(STAT_DOWNLOADS)


@router.callback_query(F.data.startswith("m:"))
async def music_callback(callback: CallbackQuery, bot: Bot) -> None:
    payload = callback.data or ""
    parts = payload.split(":")
    action = parts[1] if len(parts) > 1 else ""
    if action == "n":
        await callback.answer()
        return
    if len(parts) < 3:
        await callback.answer("❌ Noto'g'ri so'rov.", show_alert=True)
        return
    session_id = parts[2]
    stored = await get_owned_session(session_id, callback.from_user.id, "music")
    if stored is None:
        await callback.answer("❌ Qidiruv eskirgan. Qaytadan qidiring.", show_alert=True)
        return
    data = dict(stored.data)
    results: list[dict] = list(data.get("results") or [])

    if action == "x":
        await callback.answer()
        if callback.message is not None:
            try:
                await callback.message.delete()
            except Exception:
                pass
        return

    if action == "p":
        if len(parts) < 4:
            await callback.answer("❌ Noto'g'ri sahifa.", show_alert=True)
            return
        try:
            page = int(parts[3])
        except ValueError:
            await callback.answer("❌ Noto'g'ri sahifa.", show_alert=True)
            return
        max_page = max(0, (len(results) - 1) // SEARCH_PAGE_SIZE)
        page = max(0, min(page, max_page))
        await set_music_page(session_id, data, page)
        text = render_music_page(
            str(data.get("query") or ""),
            results,
            page,
            data.get("recognized") or None,
        )
        if callback.message is not None:
            try:
                await callback.message.edit_text(
                    text,
                    reply_markup=music_page_keyboard(session_id, page, len(results)),
                )
            except Exception:
                pass
        await callback.answer()
        return

    if action != "s" or len(parts) < 5:
        await callback.answer()
        return

    try:
        page = int(parts[3])
        local = int(parts[4])
    except ValueError:
        await callback.answer("❌ Noto'g'ri tanlov.", show_alert=True)
        return
    index = page * SEARCH_PAGE_SIZE + local
    if index < 0 or index >= len(results):
        await callback.answer("❌ Trek topilmadi.", show_alert=True)
        return

    await callback.answer()
    if callback.message is None:
        return
    wait_message = await callback.message.answer("⏳")
    try:
        await _send_track(bot, callback.message.chat.id, results[index])
    except downloader.FileTooLargeError:
        await callback.message.answer(
            "❌ Audio fayl 50 MB dan katta. Boshqa trekni tanlab ko'ring."
        )
    except downloader.MediaDownloadError:
        await callback.message.answer(
            "❌ Audio yuklab bo'lmadi. Birozdan so'ng qayta urinib ko'ring."
        )
    except Exception as exc:
        logger.exception("Track send failed: %s", exc)
        await callback.message.answer("❌ Kutilmagan xatolik yuz berdi.")
    finally:
        await safe_delete(wait_message)

from __future__ import annotations

import asyncio
import contextlib
import logging
import tempfile

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import StateFilter
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from bot.config import load_config
from bot.constants import (
    AI_PRICE_UZS,
    SEARCH_PAGE_SIZE,
    SETTING_CAPTION_AD,
    SETTING_MUSIC_SEARCH_ENABLED,
)
from bot.database import (
    delete_audio_cache,
    get_audio_cache,
    get_setting,
    is_ai_active,
    record_download,
    save_audio_cache,
    update_session_data,
)
from bot.keyboards import (
    ai_paywall_keyboard,
    music_page_keyboard,
    playlist_controls_keyboard,
)
from bot.services import downloader
from bot.services.ai_engine import parse_intent_heuristic
from bot.services.music_ui import render_music_page, send_music_results
from bot.services.playlist_engine import create_ai_playlist, format_playlist_text
from bot.services.recommendation_engine import get_recommendations
from bot.services.sessions import get_owned_session, set_music_page
from bot.utils import extract_url, make_caption, safe_delete

logger = logging.getLogger(__name__)
router = Router(name="search")
_config = load_config()


@router.message(StateFilter(None), F.chat.type == "private", F.text, ~F.text.startswith("/"))
async def search_message(message: Message, bot: Bot) -> None:
    text = (message.text or "").strip()
    if not text:
        return
    if extract_url(text):
        return
    query = text[:300]
    if message.from_user and message.from_user.id != _config.admin_id:
        search_enabled = str(await get_setting(SETTING_MUSIC_SEARCH_ENABLED, "1") or "1") == "1"
        if not search_enabled:
            await message.answer("🔎 Musiqa qidiruvi vaqtincha o'chirilgan.")
            return
    parsed = parse_intent_heuristic(query)
    if parsed.intent in ("playlist", "recommend", "similar") and message.from_user:
        if int(message.from_user.id) != _config.admin_id and not await is_ai_active(int(message.from_user.id)):
            await message.answer(
                f"🤖 <b>AI rejim pulli:</b> {AI_PRICE_UZS} so‘m / 1 oy.\n\n"
                "Chekni yuborish uchun tugmani bosing — admin tasdiqlagach ochiladi. "
                "Oddiy musiqa qidiruvi bepul ishlaydi.",
                reply_markup=ai_paywall_keyboard(),
            )
            return
    wait_message = await message.reply("⏳")
    try:
        if parsed.intent == "playlist":
            playlist, tracks, _parsed = await create_ai_playlist(
                query,
                user_id=message.from_user.id,
                intent=parsed,
            )
            await message.answer(
                format_playlist_text(playlist, tracks),
                reply_markup=playlist_controls_keyboard(int(playlist.id), 1, len(tracks)),
            )
            return
        if parsed.intent in ("recommend", "similar"):
            ai_results, _ai_parsed = await get_recommendations(
                query,
                user_id=message.from_user.id,
                intent=parsed,
            )
            if not ai_results:
                await message.answer("❌ Mos musiqa topilmadi. Boshqacha nom yozib ko'ring.")
                return
            await send_music_results(
                bot=bot,
                chat_id=message.chat.id,
                user_id=message.from_user.id,
                query=query,
                results=ai_results,
                source="ai",
            )
            return
        results, background = await downloader.search_first_page(query)
        if not results and background is not None:
            results = await background
            background = None
        if not results:
            await message.answer(
                "❌ Hech narsa topilmadi. Boshqacha nom yozib ko'ring yoki havola yuboring."
            )
            return
        session_id = await send_music_results(
            bot=bot,
            chat_id=message.chat.id,
            user_id=message.from_user.id,
            query=query,
            results=results,
        )
        if background is not None:
            async def _fill_session() -> None:
                try:
                    full_results = await background
                    if full_results and len(full_results) > len(results):
                        await update_session_data(
                            session_id,
                            {
                                "query": query,
                                "results": full_results,
                                "page": 0,
                                "source": "search",
                                "recognized": {},
                            },
                        )
                except Exception as exc:
                    logger.debug("Background search fill failed: %s", exc)

            asyncio.create_task(_fill_session())
    except Exception as exc:
        logger.exception("Search message failed: %s", exc)
        await message.answer("❌ Qidiruvda xatolik yuz berdi. Birozdan so'ng qayta urinib ko'ring.")
    finally:
        await safe_delete(wait_message)


async def _upload_action_loop(bot: Bot, chat_id: int) -> None:
    while True:
        try:
            await bot.send_chat_action(chat_id=chat_id, action="upload_audio")
        except Exception as exc:
            logger.debug("upload_audio action failed: %s", exc)
            return
        await asyncio.sleep(4)


async def _send_track(
    bot: Bot,
    chat_id: int,
    result: dict,
    favorite_callback: str | None = None,
) -> None:
    signature = await get_setting(SETTING_CAPTION_AD)
    favorite_markup = None
    if favorite_callback:
        favorite_markup = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="❤️ Saqlash", callback_data=favorite_callback)]]
        )
    track_key = str(result.get("id") or "")
    cached = await get_audio_cache(track_key) if track_key else None
    if cached is not None:
        try:
            with contextlib.suppress(Exception):
                await bot.send_chat_action(chat_id=chat_id, action="upload_audio")
            await bot.send_audio(
                chat_id=chat_id,
                audio=cached.file_id,
                title=(cached.title or None),
                performer=(cached.performer or None),
                duration=int(cached.duration or 0) or None,
                caption=make_caption(None, signature),
                reply_markup=favorite_markup,
            )
            await record_download("music")
            return
        except TelegramBadRequest as exc:
            logger.warning("Cached track send failed: %s", exc)
            await delete_audio_cache(track_key)

    with tempfile.TemporaryDirectory(prefix="melody-audio-") as directory:
        action_task = asyncio.create_task(_upload_action_loop(bot, chat_id))
        try:
            path, info = await downloader.download_track(result, directory)
        finally:
            action_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await action_task
        title = str(info.get("title") or result.get("title") or "Audio")[:64]
        performer = str(info.get("performer") or info.get("uploader") or result.get("performer") or result.get("artist") or "")[:64]
        try:
            duration = int(info.get("duration") or result.get("duration") or 0)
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
            reply_markup=favorite_markup,
        )
        if getattr(sent, "audio", None) is not None and track_key:
            await save_audio_cache(
                track_key=track_key,
                file_id=sent.audio.file_id,
                title=title,
                performer=performer,
                duration=duration,
            )
        await record_download("music")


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
            except Exception as exc:
                logger.debug("Music result delete failed: %s", exc)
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
            except Exception as exc:
                logger.debug("Music page edit failed: %s", exc)
        await callback.answer()
        return

    if action != "s" or len(parts) < 4:
        await callback.answer()
        return

    try:
        local_number = int(parts[3])
    except ValueError:
        await callback.answer("❌ Noto'g'ri tanlov.", show_alert=True)
        return
    page = int(data.get("page") or 0)
    index = page * SEARCH_PAGE_SIZE + (local_number - 1)
    if local_number < 1 or local_number > SEARCH_PAGE_SIZE or index < 0 or index >= len(results):
        await callback.answer("❌ Trek topilmadi.", show_alert=True)
        return

    await callback.answer()
    if callback.message is None:
        return
    wait_message = await callback.message.answer("⏳")
    try:
        await _send_track(
            bot,
            callback.message.chat.id,
            results[index],
            favorite_callback=f"fav:add:{session_id}:{local_number}",
        )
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

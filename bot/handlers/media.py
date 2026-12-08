from __future__ import annotations

import hashlib
import logging
import secrets
import tempfile
from pathlib import Path
from typing import Any

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import BaseFilter, StateFilter
from aiogram.types import CallbackQuery, FSInputFile, Message

from bot.constants import (
    AUDIO_EXTENSIONS,
    IMAGE_EXTENSIONS,
    MAX_BOT_DOWNLOAD,
    MAX_UPLOAD_SIZE,
    SETTING_CAPTION_AD,
    VIDEO_EXTENSIONS,
)
from bot.database import (
    delete_media_cache,
    get_media_cache,
    get_setting,
    record_download,
    save_media_cache,
)
from bot.keyboards import download_menu_keyboard, video_actions_keyboard
from bot.services import downloader, shazam
from bot.services.music_ui import send_music_results
from bot.services.sessions import (
    create_download_session,
    create_media_session,
    get_owned_session,
)
from bot.utils import (
    detect_platform,
    esc,
    extract_url,
    format_duration,
    make_caption,
    safe_delete,
)

logger = logging.getLogger(__name__)
router = Router(name="media")


class HasUrl(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        return bool(extract_url(message.text))


def _url_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _menu_text(info: dict[str, Any]) -> str:
    title = esc(info.get("title") or "Video")
    duration = format_duration(info.get("duration"))
    uploader = esc(info.get("uploader") or "")
    meta = f"⏱ {duration}"
    if uploader:
        meta += f" | 👤 {uploader}"
    return f"🎬 <b>{title}</b>\n{meta}\n\nKerakli formatni tanlang:"


async def _send_video_with_actions(
    *,
    bot: Bot,
    chat_id: int,
    user_id: int,
    source: Path | str,
    title: str | None,
    signature: str | None,
    cache_key: str | None = None,
    source_url: str | None = None,
    performer: str | None = None,
    duration: int | None = None,
) -> bool:
    session_id = secrets.token_hex(8)
    markup = video_actions_keyboard(session_id)
    caption = make_caption(title, signature)
    sent = None
    try:
        if isinstance(source, str):
            sent = await bot.send_video(
                chat_id=chat_id,
                video=source,
                caption=caption,
                reply_markup=markup,
                supports_streaming=True,
            )
        else:
            sent = await bot.send_video(
                chat_id=chat_id,
                video=FSInputFile(source),
                caption=caption,
                reply_markup=markup,
                supports_streaming=True,
            )
    except TelegramBadRequest:
        try:
            if isinstance(source, str):
                sent = await bot.send_document(
                    chat_id=chat_id,
                    document=source,
                    caption=caption,
                    reply_markup=markup,
                )
            else:
                sent = await bot.send_document(
                    chat_id=chat_id,
                    document=FSInputFile(source),
                    caption=caption,
                    reply_markup=markup,
                )
        except TelegramBadRequest as exc:
            logger.warning("Video/document send failed: %s", exc)
            return False
    file_id = None
    file_size = 0
    if getattr(sent, "video", None) is not None:
        file_id = sent.video.file_id
        file_size = sent.video.file_size or 0
    elif getattr(sent, "document", None) is not None:
        file_id = sent.document.file_id
        file_size = sent.document.file_size or 0
    if not file_id:
        return False
    if not file_size and isinstance(source, Path) and source.exists():
        file_size = source.stat().st_size
    await create_media_session(
        user_id=user_id,
        file_id=file_id,
        media_type="video",
        title=title,
        sid=session_id,
        source_url=source_url,
        file_size=file_size,
        performer=performer,
        duration=duration,
    )
    if cache_key:
        await save_media_cache(
            url_hash=cache_key,
            file_id=file_id,
            media_type="video",
        )
    return True


async def _send_direct_media(
    *, bot: Bot, chat_id: int, user_id: int, url: str, platform: str
) -> None:
    signature = await get_setting(SETTING_CAPTION_AD)
    with tempfile.TemporaryDirectory(prefix="melody-direct-") as directory:
        files = await downloader.download_media(url, directory)
        if not files:
            await bot.send_message(
                chat_id,
                "❌ Media yuklab bo'lmadi. Havola yopiq bo'lishi yoki cookies talab qilishi mumkin.",
            )
            return
        sent_any = False
        for path in files:
            try:
                if path.stat().st_size > MAX_UPLOAD_SIZE:
                    continue
                suffix = path.suffix.lower()
                if suffix in IMAGE_EXTENSIONS:
                    await bot.send_photo(
                        chat_id=chat_id,
                        photo=FSInputFile(path),
                        caption=make_caption(None, signature),
                    )
                    sent_any = True
                elif suffix in VIDEO_EXTENSIONS:
                    delivered = await _send_video_with_actions(
                        bot=bot,
                        chat_id=chat_id,
                        user_id=user_id,
                        source=path,
                        title=None,
                        signature=signature,
                        source_url=url,
                    )
                    if delivered:
                        sent_any = True
                        await record_download("video")
                elif suffix in AUDIO_EXTENSIONS:
                    await bot.send_audio(
                        chat_id=chat_id,
                        audio=FSInputFile(path),
                        title=platform.capitalize()[:64],
                        caption=make_caption(None, signature),
                    )
                    sent_any = True
                    await record_download("music")
                else:
                    await bot.send_document(
                        chat_id=chat_id,
                        document=FSInputFile(path),
                        caption=make_caption(None, signature),
                    )
                    sent_any = True
            except TelegramBadRequest as exc:
                logger.warning("Direct media send failed: %s", exc)
            except Exception as exc:
                logger.exception("Direct media send error: %s", exc)
        if not sent_any:
            await bot.send_message(
                chat_id,
                "❌ Fayl 50 MB limitidan katta yoki yuborishning imkoni bo'lmadi.",
            )


@router.message(StateFilter(None), F.chat.type == "private", HasUrl())
async def url_message(message: Message, bot: Bot) -> None:
    url = extract_url(message.text)
    if not url:
        return
    platform = detect_platform(url)
    if platform is None:
        await message.reply(
            "❌ Bu havola qo'llab-quvvatlanmaydi.\n\n"
            "YouTube, Instagram, TikTok, Pinterest yoki Telegram Stories havolasini yuboring."
        )
        return
    wait_message = await message.reply("⏳")
    try:
        if platform == "youtube":
            try:
                info = await downloader.get_info(url)
            except downloader.MediaDownloadError:
                await message.answer(
                    "❌ Video ma'lumotlarini olib bo'lmadi. Havolani tekshirib qayta yuboring."
                )
                return
            session_info = dict(info)
            session_info["url"] = info.get("url") or url
            session_id = await create_download_session(
                user_id=message.from_user.id,
                info=session_info,
            )
            await message.answer(
                _menu_text(session_info),
                reply_markup=download_menu_keyboard(session_id),
            )
        else:
            await _send_direct_media(
                bot=bot,
                chat_id=message.chat.id,
                user_id=message.from_user.id,
                url=url,
                platform=platform,
            )
    except Exception as exc:
        logger.exception("URL handling failed: %s", exc)
        await message.answer("❌ Kutilmagan xatolik yuz berdi. Qayta urinib ko'ring.")
    finally:
        await safe_delete(wait_message)


async def _youtube_mp3_with_fallback(url: str, info: dict[str, Any], directory: str) -> tuple[Path, dict[str, Any]]:
    try:
        return await downloader.download_audio(url, directory)
    except downloader.FileTooLargeError:
        raise
    except downloader.MediaDownloadError:
        title = str(info.get("title") or "")
        performer = str(info.get("uploader") or "")
        query = f"{performer} {title}".strip() or title
        if not query:
            raise
        result = {
            "id": f"yt:{info.get('id') or _url_hash(url)[:16]}",
            "title": title,
            "performer": performer,
            "artist": performer,
            "duration": info.get("duration") or 0,
            "url": url,
            "webpage_url": url,
            "direct_url": None,
            "thumbnail": info.get("thumbnail"),
            "source": "youtube",
        }
        return await downloader.download_track(result, directory)


@router.callback_query(F.data.startswith("d:"))
async def download_callback(callback: CallbackQuery, bot: Bot) -> None:
    parts = (callback.data or "").split(":")
    if len(parts) < 3:
        await callback.answer("❌ Noto'g'ri so'rov.", show_alert=True)
        return
    action, session_id = parts[1], parts[2]
    stored = await get_owned_session(session_id, callback.from_user.id, "download")
    if stored is None:
        await callback.answer("❌ Tanlov eskirgan. Havolani qayta yuboring.", show_alert=True)
        return
    info = dict(stored.data)
    url = str(info.get("url") or "")
    if not url:
        await callback.answer("❌ Havola topilmadi.", show_alert=True)
        return
    await callback.answer()
    if callback.message is None:
        return
    chat_id = callback.message.chat.id
    user_id = callback.from_user.id
    wait_message = await callback.message.answer("⏳")
    signature = await get_setting(SETTING_CAPTION_AD)
    try:
        if action == "v":
            try:
                height = int(parts[3]) if len(parts) > 3 else 720
            except ValueError:
                height = 720
            cache_key = _url_hash(f"{url}|video:{height}")
            cached = await get_media_cache(cache_key)
            if cached is not None:
                delivered = await _send_video_with_actions(
                    bot=bot,
                    chat_id=chat_id,
                    user_id=user_id,
                    source=cached.file_id,
                    title=info.get("title"),
                    signature=signature,
                    cache_key=cache_key,
                    source_url=url,
                    performer=info.get("uploader"),
                    duration=info.get("duration"),
                )
                if delivered:
                    await record_download("video")
                    return
                await delete_media_cache(cache_key)
            with tempfile.TemporaryDirectory(prefix="melody-video-") as directory:
                path, summary = await downloader.download_video(url, height, directory)
                title = summary.get("title") or info.get("title") or "Video"
                delivered = await _send_video_with_actions(
                    bot=bot,
                    chat_id=chat_id,
                    user_id=user_id,
                    source=path,
                    title=title,
                    signature=signature,
                    cache_key=cache_key,
                    source_url=url,
                    performer=summary.get("uploader") or info.get("uploader"),
                    duration=summary.get("duration") or info.get("duration"),
                )
                if not delivered:
                    await bot.send_message(chat_id, "❌ Videoni yuborib bo'lmadi.")
                    return
                await record_download("video")
        elif action == "a":
            cache_key = _url_hash(f"{url}|audio")
            cached = await get_media_cache(cache_key)
            if cached is not None:
                try:
                    await bot.send_audio(
                        chat_id=chat_id,
                        audio=cached.file_id,
                        caption=make_caption(None, signature),
                    )
                    await record_download("music")
                    return
                except TelegramBadRequest as exc:
                    logger.warning("Cached audio send failed: %s", exc)
                    await delete_media_cache(cache_key)
            with tempfile.TemporaryDirectory(prefix="melody-mp3-") as directory:
                path, summary = await _youtube_mp3_with_fallback(url, info, directory)
                title = str(summary.get("title") or info.get("title") or "Audio")[:64]
                performer = str(summary.get("uploader") or summary.get("performer") or info.get("uploader") or "")[:64]
                try:
                    duration = int(summary.get("duration") or info.get("duration") or 0)
                except (TypeError, ValueError):
                    duration = 0
                thumbnail_url = summary.get("thumbnail") or info.get("thumbnail")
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
                if getattr(sent, "audio", None) is not None:
                    await save_media_cache(
                        url_hash=cache_key,
                        file_id=sent.audio.file_id,
                        media_type="audio",
                    )
                await record_download("music")
        elif action == "s":
            with tempfile.TemporaryDirectory(prefix="melody-shazam-") as directory:
                result = {
                    "id": f"yt:{info.get('id') or _url_hash(url)[:16]}",
                    "title": str(info.get("title") or ""),
                    "performer": str(info.get("uploader") or ""),
                    "artist": str(info.get("uploader") or ""),
                    "duration": info.get("duration") or 0,
                    "url": url,
                    "webpage_url": url,
                    "direct_url": None,
                    "thumbnail": info.get("thumbnail"),
                    "source": "youtube",
                }
                path, _summary = await downloader.download_track(result, directory)
                recognized = await shazam.recognize_file(path, directory)
                await record_download("shazam")
                if not recognized:
                    await bot.send_message(
                        chat_id,
                        "❌ Qo'shiq aniqlanmadi. Boshqa video yoki audio bilan urinib ko'ring.",
                    )
                    return
                query = f"{recognized.get('artist') or ''} {recognized.get('title') or ''}".strip()
                results = await downloader.search_music(query)
                if not results and recognized.get("title"):
                    results = await downloader.search_music(str(recognized["title"]))
                if not results:
                    await bot.send_message(
                        chat_id,
                        f"🎵 <b>Topildi:</b> {esc(recognized.get('artist') or '')} - {esc(recognized.get('title') or '')}\n\n"
                        "❌ Musiqa ro'yxatini shakllantirib bo'lmadi.",
                    )
                    return
                await send_music_results(
                    bot=bot,
                    chat_id=chat_id,
                    user_id=user_id,
                    query=query,
                    results=results,
                    source="shazam",
                    recognized=recognized,
                )
        else:
            await bot.send_message(chat_id, "❌ Noma'lum amal.")
    except downloader.FileTooLargeError:
        await bot.send_message(
            chat_id,
            "❌ Fayl 50 MB limitidan katta. Pastroq sifatni yoki MP3 variantini tanlang.",
        )
    except downloader.MediaDownloadError:
        await bot.send_message(
            chat_id,
            "❌ Media yuklab bo'lmadi. Havolani tekshirib qayta urinib ko'ring.",
        )
    except Exception as exc:
        logger.exception("Download callback failed: %s", exc)
        await bot.send_message(chat_id, "❌ Kutilmagan xatolik yuz berdi.")
    finally:
        await safe_delete(wait_message)


@router.callback_query(F.data.startswith("v:"))
async def video_action_callback(callback: CallbackQuery, bot: Bot) -> None:
    parts = (callback.data or "").split(":")
    if len(parts) < 3:
        await callback.answer("❌ Noto'g'ri so'rov.", show_alert=True)
        return
    action, session_id = parts[1], parts[2]
    stored = await get_owned_session(session_id, callback.from_user.id, "media")
    if stored is None:
        await callback.answer("❌ Tugma eskirgan.", show_alert=True)
        return
    file_id = str(stored.data.get("file_id") or "")
    if not file_id:
        await callback.answer("❌ Media topilmadi.", show_alert=True)
        return
    source_url = str(stored.data.get("source_url") or "")
    try:
        file_size = int(stored.data.get("file_size") or 0)
    except (TypeError, ValueError):
        file_size = 0
    await callback.answer()
    if callback.message is None:
        return
    chat_id = callback.message.chat.id
    user_id = callback.from_user.id
    title = str(stored.data.get("title") or "")[:64]
    performer = str(stored.data.get("performer") or "")[:64]
    try:
        duration = int(stored.data.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0
    wait_message = await callback.message.answer("⏳")
    signature = await get_setting(SETTING_CAPTION_AD)
    try:
        with tempfile.TemporaryDirectory(prefix="melody-video-action-") as directory:
            source = Path(directory) / "source.bin"

            async def _get_audio_source() -> Path:
                if file_size > MAX_BOT_DOWNLOAD and source_url:
                    audio_path, _summary = await downloader.download_audio(source_url, directory)
                    return audio_path
                try:
                    await bot.download(file_id, destination=source)
                    return source
                except TelegramBadRequest as exc:
                    if not source_url:
                        logger.warning("Video file download failed: %s", exc)
                        raise downloader.MediaDownloadError(
                            "Fayl 20 MB dan katta, uni bot orqali yuklab bo'lmadi."
                        ) from exc
                    audio_path, _summary = await downloader.download_audio(source_url, directory)
                    return audio_path

            if action == "s":
                audio_source = await _get_audio_source()
                recognized = await shazam.recognize_file(audio_source, directory)
                await record_download("shazam")
                if not recognized:
                    await bot.send_message(
                        chat_id,
                        "❌ Qo'shiq aniqlanmadi. Boshqa video bilan urinib ko'ring.",
                    )
                    return
                query = f"{recognized.get('artist') or ''} {recognized.get('title') or ''}".strip()
                results = await downloader.search_music(query)
                if not results and recognized.get("title"):
                    results = await downloader.search_music(str(recognized["title"]))
                if not results:
                    await bot.send_message(
                        chat_id,
                        f"🎵 <b>Topildi:</b> {esc(recognized.get('artist') or '')} - {esc(recognized.get('title') or '')}\n\n"
                        "❌ Musiqa ro'yxatini shakllantirib bo'lmadi.",
                    )
                    return
                await send_music_results(
                    bot=bot,
                    chat_id=chat_id,
                    user_id=user_id,
                    query=query,
                    results=results,
                    source="shazam",
                    recognized=recognized,
                )
            elif action == "a":
                audio_source = await _get_audio_source()
                if audio_source.suffix.lower() != ".mp3":
                    output = Path(directory) / "audio.mp3"
                    downloader.extract_mp3(audio_source, output)
                    audio_source = output
                await bot.send_audio(
                    chat_id=chat_id,
                    audio=FSInputFile(audio_source),
                    title=title or "Video audio",
                    performer=performer or None,
                    duration=duration or None,
                    caption=make_caption(None, signature),
                )
                await record_download("music")
            else:
                await bot.send_message(chat_id, "❌ Noma'lum amal.")
    except downloader.FileTooLargeError:
        await bot.send_message(chat_id, "❌ Audio fayl 50 MB limitidan katta.")
    except downloader.MediaDownloadError:
        await bot.send_message(
            chat_id,
            "❌ Audio ajratib olishning imkoni bo'lmadi. "
            "Fayl 20 MB dan katta bo'lsa, pastroq sifatda qayta yuklang.",
        )
    except Exception as exc:
        logger.exception("Video action failed: %s", exc)
        await bot.send_message(chat_id, "❌ Kutilmagan xatolik yuz berdi.")
    finally:
        await safe_delete(wait_message)

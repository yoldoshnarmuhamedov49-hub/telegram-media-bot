from __future__ import annotations

import hashlib
import logging
import secrets
import tempfile
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import BaseFilter, StateFilter
from aiogram.types import CallbackQuery, FSInputFile, Message

from bot.constants import (
    AUDIO_EXTENSIONS,
    IMAGE_EXTENSIONS,
    MAX_BOT_DOWNLOAD,
    MAX_UPLOAD_SIZE,
    SETTING_SIGNATURE,
    STAT_DOWNLOADS,
    STAT_SHAZAM,
    VIDEO_EXTENSIONS,
)
from bot.database import (
    delete_media_cache,
    get_media_cache,
    get_setting,
    increment_stat,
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


def _cache_base(info: dict) -> str:
    base = str(info.get("id") or "")
    if base:
        return base
    source = str(info.get("url") or "")
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:24]


def _menu_text(info: dict) -> str:
    title = esc(info.get("title") or "Video")
    duration = format_duration(info.get("duration"))
    uploader = esc(info.get("uploader") or "")
    meta = f"вЏ± {duration}"
    if uploader:
        meta += f" | рџ‘¤ {uploader}"
    return f"рџЋ¬ <b>{title}</b>\n{meta}\n\nKerakli formatni tanlang:"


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
    if sent.video is not None:
        file_id = sent.video.file_id
        file_size = sent.video.file_size or 0
    elif sent.document is not None:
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
            cache_key=cache_key,
            file_id=file_id,
            media_type="video",
            title=title,
        )
    return True


async def _send_direct_media(
    *, bot: Bot, chat_id: int, user_id: int, url: str, platform: str
) -> None:
    signature = await get_setting(SETTING_SIGNATURE)
    with tempfile.TemporaryDirectory(prefix="melody-direct-") as directory:
        files = await downloader.download_media(url, directory)
        if not files:
            await bot.send_message(
                chat_id,
                "вќЊ Media yuklab bo'lmadi. Havola yopiq bo'lishi yoki cookies talab qilishi mumkin.",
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
                        await increment_stat(STAT_DOWNLOADS)
                elif suffix in AUDIO_EXTENSIONS:
                    await bot.send_audio(
                        chat_id=chat_id,
                        audio=FSInputFile(path),
                        title=platform.capitalize()[:64],
                        caption=make_caption(None, signature),
                    )
                    sent_any = True
                    await increment_stat(STAT_DOWNLOADS)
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
                "вќЊ Fayl 50 MB limitidan katta yoki yuborishning imkoni bo'lmadi.",
            )


@router.message(StateFilter(None), HasUrl())
async def url_message(message: Message, bot: Bot) -> None:
    url = extract_url(message.text)
    if not url:
        return
    platform = detect_platform(url)
    if platform is None:
        await message.reply(
            "вќЊ Bu havola qo'llab-quvvatlanmaydi.\n\n"
            "YouTube, Instagram, TikTok, Pinterest yoki Telegram Stories havolasini yuboring."
        )
        return
    wait_message = await message.reply("вЏі")
    try:
        if platform == "youtube":
            try:
                info = await downloader.get_info(url)
            except downloader.MediaDownloadError:
                await message.answer(
                    "вќЊ Video ma'lumotlarini olib bo'lmadi. Havolani tekshirib qayta yuboring."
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
        await message.answer("вќЊ Kutilmagan xatolik yuz berdi. Qayta urinib ko'ring.")
    finally:
        await safe_delete(wait_message)


@router.callback_query(F.data.startswith("d:"))
async def download_callback(callback: CallbackQuery, bot: Bot) -> None:
    parts = (callback.data or "").split(":")
    if len(parts) < 3:
        await callback.answer("вќЊ Noto'g'ri so'rov.", show_alert=True)
        return
    action, session_id = parts[1], parts[2]
    stored = await get_owned_session(session_id, callback.from_user.id, "download")
    if stored is None:
        await callback.answer("вќЊ Tanlov eskirgan. Havolani qayta yuboring.", show_alert=True)
        return
    info = dict(stored.data)
    url = str(info.get("url") or "")
    if not url:
        await callback.answer("вќЊ Havola topilmadi.", show_alert=True)
        return
    await callback.answer()
    if callback.message is None:
        return
    chat_id = callback.message.chat.id
    user_id = callback.from_user.id
    wait_message = await callback.message.answer("вЏі")
    signature = await get_setting(SETTING_SIGNATURE)
    try:
        if action == "v":
            try:
                height = int(parts[3]) if len(parts) > 3 else 720
            except ValueError:
                height = 720
            cache_key = f"video:{_cache_base(info)}:{height}"
            cached = await get_media_cache(cache_key)
            if cached is not None:
                delivered = await _send_video_with_actions(
                    bot=bot,
                    chat_id=chat_id,
                    user_id=user_id,
                    source=cached.file_id,
                    title=cached.title or info.get("title"),
                    signature=signature,
                    cache_key=cache_key,
                    source_url=url,
                    performer=info.get("uploader"),
                    duration=info.get("duration"),
                )
                if delivered:
                    await increment_stat(STAT_DOWNLOADS)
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
                    await bot.send_message(chat_id, "вќЊ Videoni yuborib bo'lmadi.")
                    return
                await increment_stat(STAT_DOWNLOADS)
        elif action == "a":
            cache_key = f"audio:{_cache_base(info)}"
            cached = await get_media_cache(cache_key)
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
                    logger.warning("Cached audio send failed: %s", exc)
                    await delete_media_cache(cache_key)
            with tempfile.TemporaryDirectory(prefix="melody-mp3-") as directory:
                path, summary = await downloader.download_audio(url, directory)
                title = str(summary.get("title") or info.get("title") or "Audio")[:64]
                performer = str(summary.get("uploader") or info.get("uploader") or "")[:64]
                duration_value = summary.get("duration") or info.get("duration") or 0
                try:
                    duration = int(duration_value)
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
                if sent.audio is not None:
                    await save_media_cache(
                        cache_key=cache_key,
                        file_id=sent.audio.file_id,
                        media_type="audio",
                        title=title,
                    )
                await increment_stat(STAT_DOWNLOADS)
        elif action == "s":
            with tempfile.TemporaryDirectory(prefix="melody-shazam-") as directory:
                path, _summary = await downloader.download_audio(url, directory)
                recognized = await shazam.recognize_file(path, directory)
                await increment_stat(STAT_SHAZAM)
                if not recognized:
                    await bot.send_message(
                        chat_id,
                        "вќЊ Qo'shiq aniqlanmadi. Boshqa video yoki audio bilan urinib ko'ring.",
                    )
                    return
                query = f"{recognized['title']} {recognized.get('artist') or ''}".strip()
                results = await downloader.search(query)
                if not results and recognized.get("artist"):
                    results = await downloader.search(str(recognized["title"]))
                if not results:
                    await bot.send_message(
                        chat_id,
                        f"рџЋµ <b>Topildi:</b> {esc(recognized['title'])} вЂ” "
                        f"{esc(recognized.get('artist') or '')}\n\n"
                        "вќЊ Musiqa ro'yxatini shakllantirib bo'lmadi.",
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
            await bot.send_message(chat_id, "вќЊ Noma'lum amal.")
    except downloader.FileTooLargeError:
        await bot.send_message(
            chat_id,
            "вќЊ Fayl 50 MB limitidan katta. Pastroq sifatni yoki MP3 variantini tanlang.",
        )
    except downloader.MediaDownloadError:
        await bot.send_message(
            chat_id,
            "вќЊ Media yuklab bo'lmadi. Havolani tekshirib qayta urinib ko'ring.",
        )
    except Exception as exc:
        logger.exception("Download callback failed: %s", exc)
        await bot.send_message(chat_id, "вќЊ Kutilmagan xatolik yuz berdi.")
    finally:
        await safe_delete(wait_message)


@router.callback_query(F.data.startswith("v:"))
async def video_action_callback(callback: CallbackQuery, bot: Bot) -> None:
    parts = (callback.data or "").split(":")
    if len(parts) < 3:
        await callback.answer("вќЊ Noto'g'ri so'rov.", show_alert=True)
        return
    action, session_id = parts[1], parts[2]
    stored = await get_owned_session(session_id, callback.from_user.id, "media")
    if stored is None:
        await callback.answer("вќЊ Tugma eskirgan.", show_alert=True)
        return
    file_id = str(stored.data.get("file_id") or "")
    if not file_id:
        await callback.answer("вќЊ Media topilmadi.", show_alert=True)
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
    duration_value = stored.data.get("duration") or 0
    try:
        duration = int(duration_value)
    except (TypeError, ValueError):
        duration = 0
    wait_message = await callback.message.answer("вЏі")
    signature = await get_setting(SETTING_SIGNATURE)
    try:
        with tempfile.TemporaryDirectory(prefix="melody-video-action-") as directory:
            source = Path(directory) / "source.bin"

            async def _get_audio_source() -> Path:
                if file_size > MAX_BOT_DOWNLOAD and source_url:
                    audio_path, _summary = await downloader.download_audio(
                        source_url, directory
                    )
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
                    audio_path, _summary = await downloader.download_audio(
                        source_url, directory
                    )
                    return audio_path

            if action == "s":
                audio_source = await _get_audio_source()
                recognized = await shazam.recognize_file(audio_source, directory)
                await increment_stat(STAT_SHAZAM)
                if not recognized:
                    await bot.send_message(
                        chat_id,
                        "вќЊ Qo'shiq aniqlanmadi. Boshqa video bilan urinib ko'ring.",
                    )
                    return
                query = f"{recognized['title']} {recognized.get('artist') or ''}".strip()
                results = await downloader.search(query)
                if not results and recognized.get("artist"):
                    results = await downloader.search(str(recognized["title"]))
                if not results:
                    await bot.send_message(
                        chat_id,
                        f"рџЋµ <b>Topildi:</b> {esc(recognized['title'])} вЂ” "
                        f"{esc(recognized.get('artist') or '')}\n\n"
                        "вќЊ Musiqa ro'yxatini shakllantirib bo'lmadi.",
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
                await increment_stat(STAT_DOWNLOADS)
            else:
                await bot.send_message(chat_id, "вќЊ Noma'lum amal.")
    except downloader.FileTooLargeError:
        await bot.send_message(chat_id, "вќЊ Audio fayl 50 MB limitidan katta.")
    except downloader.MediaDownloadError:
        await bot.send_message(
            chat_id,
            "вќЊ Audio ajratib olishning imkoni bo'lmadi. "
            "Fayl 20 MB dan katta bo'lsa, pastroq sifatda qayta yuklang.",
        )
    except Exception as exc:
        logger.exception("Video action failed: %s", exc)
        await bot.send_message(chat_id, "вќЊ Kutilmagan xatolik yuz berdi.")
    finally:
        await safe_delete(wait_message)

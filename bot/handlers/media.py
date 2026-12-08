import os
import tempfile
import uuid

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from bot import config, database as db, keyboards as kb
from bot.client import bot
from bot.services import music_service, shazam_service, telegram_service, yt_dlp_service
from bot.states import MediaStates

router = Router()


async def send_wait(bot, chat_id, reply_to_message_id=None):
    return await telegram_service.send_wait_message(bot, chat_id, "\u23f3", reply_to_message_id)


async def handle_url(message: Message, state: FSMContext, url: str) -> None:
    chat_id = message.chat.id
    sid = uuid.uuid4().hex[:8].upper()
    wait = await telegram_service.send_wait_message(bot, chat_id, "\u23f3", message.message_id)
    if yt_dlp_service.YOUTUBE_URL_RE.search(url):
        info = yt_dlp_service.get_video_info(url)
        await wait.edit_text(
            text="\U0001F4E5 Video yuklash boshlandi. Menyu tanlash kerak.",
            reply_markup=kb.youtube_keyboard(sid),
        )
        await state.set_state(MediaStates.DL)
        await state.update_data({"sid": sid, "url": url, "chat_id": chat_id, "message_id": wait.message_id})
        return
    with tempfile.TemporaryDirectory(prefix="dl_") as tmp_dir:
        info = yt_dlp_service.download_video(url, tmp_dir)
        sent = await bot.send_video(chat_id=chat_id, video=info["file_path"], caption=info.get("title") or "")
        sent_kb = kb.media_actions_keyboard(sent.video.file_id)
        if hasattr(sent, "edit_reply_markup"):
            try:
                await sent.edit_reply_markup(reply_markup=sent_kb)
            except Exception:
                pass
        await telegram_service.delete_message(bot, chat_id, wait.message_id)
        await state.set_state(MediaStates.MEDIA)
        await state.update_data({"file_id": sent.video.file_id, "chat_id": chat_id, "kind": "video"})


@router.callback_query(F.data.startswith("dl:"))
async def download_callback_handler(query: CallbackQuery, state: FSMContext) -> None:
    data = query.data or ""
    parts = data.split(":")
    sid = parts[2] if len(parts) > 2 else ""
    opt = parts[3] if len(parts) > 3 else ""
    await query.answer()
    if state.get_state() is not MediaStates.DL:
        return
    st_data = await state.get_data()
    if st_data.get("sid") != sid:
        return
    chat_id = st_data.get("chat_id")
    wait_message_id = st_data.get("message_id")
    url = st_data.get("url")
    if not url:
        return
    if opt == "mp3":
        async with db.get_db() as session:
            await db.record_download()
        with tempfile.TemporaryDirectory(prefix="dl_") as tmp_dir:
            info = yt_dlp_service.download_audio(url, tmp_dir)
            sent_audio = await bot.send_audio(chat_id=chat_id, audio=info["file_path"], title=info["title"], performer=info["performer"])
        await telegram_service.delete_message(bot, chat_id, wait_message_id)
        await state.clear()
        return
    if opt == "sh":
        async with db.get_db() as session:
            await db.record_download()
        with tempfile.TemporaryDirectory(prefix="dl_") as tmp_dir:
            info = yt_dlp_service.download_audio(url, tmp_dir)
            res = await shazam_service.recognize(info["file_path"])
        if res is None:
            await telegram_service.delete_message(bot, chat_id, wait_message_id)
            await bot.send_message(chat_id=chat_id, text="\u274c Hech qo'shiq topilmadi.")
            return
        tracks = yt_dlp_service.search_tracks(res["title"] + " " + res["performer"], limit=10)
        if not tracks:
            await telegram_service.delete_message(bot, chat_id, wait_message_id)
            await bot.send_message(chat_id=chat_id, text="\u274c Hech qo'shiq topilmadi.")
            return
        await music_service.open_music_results(bot, state, chat_id, wait_message_id, sid, res["title"] + " " + res["performer"], tracks)
        await telegram_service.delete_message(bot, chat_id, wait_message_id)
        return
    height = 720 if opt == "720" else 360
    async with db.get_db() as session:
        await db.record_download()
    with tempfile.TemporaryDirectory(prefix="dl_") as tmp_dir:
        info = yt_dlp_service.download_video(url, tmp_dir, max_height=height)
        size = os.path.getsize(info["file_path"])
        if size <= 50 * 1024 * 1024:
            sent = await bot.send_video(chat_id=chat_id, video=info["file_path"], caption=info.get("title") or "")
            sent_kb = kb.media_actions_keyboard(sent.video.file_id)
            if hasattr(sent, "edit_reply_markup"):
                try:
                    await sent.edit_reply_markup(reply_markup=sent_kb)
                except Exception:
                    pass
            await state.set_state(MediaStates.MEDIA)
            await state.update_data({"file_id": sent.video.file_id, "chat_id": chat_id, "kind": "video"})
        else:
            await bot.send_audio(chat_id=chat_id, audio=info["file_path"], title=info.get("title") or "", performer=info.get("performer") or "")
            await state.clear()
        await telegram_service.delete_message(bot, chat_id, wait_message_id)


@router.callback_query(F.data.startswith("sh:"))
async def shazam_callback_handler(query: CallbackQuery, state: FSMContext) -> None:
    data = query.data or ""
    file_id = data[3:]
    await query.answer()
    if not file_id:
        return
    chat_id = query.message.chat.id if query.message else None
    wait = await telegram_service.send_wait_message(bot, chat_id, "\u23f3")
    async with db.get_db() as session:
        await db.record_download()
    with tempfile.TemporaryDirectory(prefix="sh_") as tmp_dir:
        path = await telegram_service.download_file_to_path(bot, file_id, tmp_dir)
        cut_path = os.path.join(tmp_dir, "cut.mp3")
        shazam_service.cut_audio(path, cut_path)
        res = await shazam_service.recognize(cut_path)
    if res is None:
        await telegram_service.delete_message(bot, chat_id, wait.message_id)
        await bot.send_message(chat_id=chat_id, text="\u274c Hech qo'shiq topilmadi.")
        return
    query_text = res["title"] + " " + res["performer"]
    tracks = yt_dlp_service.search_tracks(query_text, limit=10)
    if not tracks:
        await telegram_service.delete_message(bot, chat_id, wait.message_id)
        await bot.send_message(chat_id=chat_id, text="\u274c Hech qo'shiq topilmadi.")
        return
    await music_service.open_music_results(bot, state, chat_id, wait.message_id, uuid.uuid4().hex[:8].upper(), query_text, tracks)
    await telegram_service.delete_message(bot, chat_id, wait.message_id)


@router.callback_query(F.data.startswith("aud:"))
async def audio_callback_handler(query: CallbackQuery, state: FSMContext) -> None:
    data = query.data or ""
    file_id = data[3:]
    await query.answer()
    if not file_id:
        return
    chat_id = query.message.chat.id if query.message else None
    async with db.get_db() as session:
        await db.record_download()
    with tempfile.TemporaryDirectory(prefix="aud_") as tmp_dir:
        path = await telegram_service.download_file_to_path(bot, file_id, tmp_dir)
        final_path = os.path.join(tmp_dir, "audio.mp3")
        shazam_service.cut_audio(path, final_path, duration=300)
        sent_audio = await bot.send_audio(chat_id=chat_id, audio=final_path, title="Qo'shiq", performer="Qo'shiq")


@router.message(F.video)
@router.message(F.voice)
@router.message(F.audio)
@router.message(F.video_note)
async def user_media_message_handler(message: Message, state: FSMContext) -> None:
    file_id = None
    if message.video is not None:
        file_id = message.video.file_id
    elif message.voice is not None:
        file_id = message.voice.file_id
    elif message.audio is not None:
        file_id = message.audio.file_id
    elif message.video_note is not None:
        file_id = message.video_note.file_id
    if not file_id:
        return
    chat_id = message.chat.id
    wait = await telegram_service.send_wait_message(bot, chat_id, "\u23f3", message.message_id)
    async with db.get_db() as session:
        await db.record_download()
    with tempfile.TemporaryDirectory(prefix="sh_") as tmp_dir:
        path = await telegram_service.download_file_to_path(bot, file_id, tmp_dir)
        cut_path = os.path.join(tmp_dir, "cut.mp3")
        shazam_service.cut_audio(path, cut_path)
        res = await shazam_service.recognize(cut_path)
    if res is None:
        await telegram_service.delete_message(bot, chat_id, wait.message_id)
        await bot.send_message(chat_id=chat_id, text="\u274c Hech qo'shiq topilmadi.")
        return
    query_text = res["title"] + " " + res["performer"]
    tracks = yt_dlp_service.search_tracks(query_text, limit=10)
    if not tracks:
        await telegram_service.delete_message(bot, chat_id, wait.message_id)
        await bot.send_message(chat_id=chat_id, text="\u274c Hech qo'shiq topilmadi.")
        return
    await music_service.open_music_results(bot, state, chat_id, wait.message_id, uuid.uuid4().hex[:8].upper(), query_text, tracks)
    await telegram_service.delete_message(bot, chat_id, wait.message_id)

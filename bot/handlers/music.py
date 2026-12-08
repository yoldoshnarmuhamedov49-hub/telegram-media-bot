import uuid

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from bot import config, database as db, keyboards as kb
from bot.client import bot
from bot.services import music_service, telegram_service, yt_dlp_service
from bot.states import MusicStates

router = Router()

MUSIC_TEXT_FILTER = F.text & ~Command("start") & ~Command("help") & ~Command("admin") & ~Command("ping")


async def run_music_search(message: Message, state: FSMContext, query: str) -> None:
    sid = uuid.uuid4().hex[:8].upper()
    wait = await telegram_service.send_wait_message(bot, message.chat.id, "\u23f3", message.message_id)
    tracks = yt_dlp_service.search_tracks(query, limit=10)
    if not tracks:
        await wait.edit_text("\u274c Hech qo'shiq topilmadi. Boshqa so'rov bilan urinib ko'ring.")
        await state.clear()
        return
    await music_service.open_music_results(bot, state, message.chat.id, wait.message_id, sid, query, tracks)


@router.message(MUSIC_TEXT_FILTER)
async def text_message_handler(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    if not text or text.startswith("/"):
        return
    current_state = state.get_state()
    if current_state is not None and current_state not in (MusicStates.SEARCH, MusicStates.RESULTS):
        return
    if yt_dlp_service.YOUTUBE_URL_RE.search(text):
        from bot.handlers import media as media_handlers

        await media_handlers.handle_url(message, state, text)
        return
    await run_music_search(message, state, text)


@router.callback_query(F.data.startswith("m:s:"))
async def music_callback_handler(query: CallbackQuery, state: FSMContext) -> None:
    data = query.data or ""
    parts = data.split(":")
    sid = parts[2] if len(parts) > 2 else ""
    val = parts[3] if len(parts) > 3 else ""
    await query.answer()
    if state.get_state() is not MusicStates.RESULTS:
        return
    st_data = await state.get_data()
    if st_data.get("sid") != sid:
        return
    chat_id = query.message.chat.id if query.message else st_data.get("chat_id")
    message_id = query.message.message_id if query.message else st_data.get("message_id")
    if val == "x":
        await state.clear()
        await telegram_service.delete_message(bot, chat_id, message_id)
        return
    if val in ("p", "n"):
        page = st_data.get("page") or 1
        tracks = st_data.get("tracks") or []
        pages = max(1, -(-len(tracks) // 10))
        if val == "p":
            page = page - 1
            if page < 1:
                return
        else:
            page = page + 1
            if page > pages:
                return
        page_tracks = tracks[(page - 1) * 10:(page - 1) * 10 + 10]
        await state.update_data({"page": page})
        await query.message.edit_text(
            text=music_service.music_message_text(st_data.get("query") or "", page_tracks, page),
            reply_markup=kb.music_keyboard(sid, page, pages),
        )
        return
    if not val.isdigit():
        return
    pos = int(val)
    tracks = st_data.get("tracks") or []
    idx = ((st_data.get("page") or 1) - 1) * 10 + (pos - 1)
    if pos < 1 or idx >= len(tracks):
        return
    track = tracks[idx]
    chat_id = st_data.get("chat_id")
    message_id = st_data.get("message_id")
    wait = await telegram_service.send_wait_message(bot, chat_id, "\u23f3", message_id)
    async with db.get_db() as session:
        cached = await db.get_cache_entry(session, track["track_id"])
    if cached is not None:
        try:
            sent_audio = await bot.send_audio(
                chat_id=chat_id,
                audio=cached.file_id,
                title=cached.title,
                performer=cached.performer,
                thumbnail=cached.thumbnail or None,
            )
        except Exception:
            sent_audio = await bot.send_audio(chat_id=chat_id, audio=cached.file_id)
        await telegram_service.delete_message(bot, chat_id, wait.message_id)
        return
    import tempfile
    with tempfile.TemporaryDirectory(prefix="music_") as tmp_dir:
        info = yt_dlp_service.download_audio(track["url"], tmp_dir)
        sent_audio = await bot.send_audio(
            chat_id=chat_id,
            audio=info["file_path"],
            title=info["title"],
            performer=info["performer"],
        )
        async with db.get_db() as session:
            await db.save_cache_entry(
                session,
                track["track_id"],
                sent_audio.audio.file_id,
                info["title"],
                info["performer"],
                info["duration"],
                info["thumbnail"],
            )
    await telegram_service.delete_message(bot, chat_id, wait.message_id)

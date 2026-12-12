from __future__ import annotations

import asyncio
import contextlib
import logging
import tempfile

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

from bot.config import load_config
from bot.constants import AI_PRICE_UZS, AI_SUBSCRIPTION_DAYS
from bot.database import (
    add_favorite,
    clear_search_history,
    create_ai_payment,
    decide_ai_payment,
    get_ai_payment,
    get_audio_cache,
    get_favorite,
    get_favorites,
    get_playlist,
    get_playlist_tracks,
    get_search_history,
    get_setting,
    get_user_preference,
    is_ai_active,
    record_download,
    remove_playlist_track,
    save_audio_cache,
    shuffle_playlist,
    upsert_user_preference,
)
from bot.keyboards import (
    ai_mood_keyboard,
    ai_paywall_keyboard,
    favorites_keyboard,
    playlist_controls_keyboard,
    user_settings_keyboard,
)
from bot.services import downloader
from bot.services.ai_engine import AIIntent, parse_intent_heuristic
from bot.services.audio_recognition import recognition_provider_name
from bot.services.music_ui import send_music_results
from bot.services.playlist_engine import create_ai_playlist, format_playlist_text
from bot.services.recommendation_engine import get_recommendations
from bot.services.sessions import get_owned_session
from bot.states import AIStates
from bot.utils import esc, format_duration, make_caption, safe_delete, safe_edit_text

logger = logging.getLogger(__name__)
router = Router(name="ai")
_config = load_config()

MOOD_QUERIES = {
    "energetic": "energetic music",
    "relax": "relaxing music",
    "romantic": "romantic love songs",
    "gaming": "gaming phonk music",
    "driving": "driving music",
    "random": "popular pop music",
}


def ai_paywall_text() -> str:
    return (
        "🤖 <b>AI rejim pulli</b>\n\n"
        f"Narx: <b>{AI_PRICE_UZS} so‘m / 1 oy</b>\n\n"
        "AI rejim kuchli web qidiruv, tavsiyalar va playlist yaratishni yoqadi. "
        "To‘lov chekini rasm yoki fayl qilib shu botga yuboring — admin tasdiqlagach 1 oyga ochiladi."
    )


async def _ai_access_state(user_id: int) -> str:
    if int(user_id) == _config.admin_id:
        return "admin"
    global_on = str(await get_setting("ai_enabled", "1") or "1") == "1"
    if not global_on:
        return "off"
    if await is_ai_active(int(user_id)):
        return "active"
    return "paywall"


async def _require_ai_access_message(message: Message) -> bool:
    state = await _ai_access_state(message.from_user.id)
    if state in ("admin", "active"):
        return True
    if state == "off":
        await message.answer("🤖 AI rejim vaqtincha o'chirilgan.")
    else:
        await message.answer(ai_paywall_text(), reply_markup=ai_paywall_keyboard())
    return False


async def _require_ai_access_callback(callback: CallbackQuery) -> bool:
    state = await _ai_access_state(callback.from_user.id)
    if state in ("admin", "active"):
        return True
    if state == "off":
        await callback.answer("🤖 AI vaqtincha o'chirilgan.", show_alert=True)
    else:
        await callback.answer("🤖 AI rejim pulli: chek yuboring.", show_alert=True)
        if callback.message is not None:
            await callback.bot.send_message(
                callback.message.chat.id,
                ai_paywall_text(),
                reply_markup=ai_paywall_keyboard(),
            )
    return False


async def _upload_action_loop(bot: Bot, chat_id: int) -> None:
    while True:
        try:
            await bot.send_chat_action(chat_id=chat_id, action="upload_audio")
        except Exception as exc:
            logger.debug("upload_audio action failed: %s", exc)
            return
        await asyncio.sleep(4)


async def _play_result(bot: Bot, chat_id: int, result: dict) -> None:
    signature = await get_setting("caption_ad")
    track_key = str(result.get("id") or "")
    cached = await get_audio_cache(track_key) if track_key else None
    if cached is not None:
        await bot.send_audio(
            chat_id=chat_id,
            audio=cached.file_id,
            title=cached.title or None,
            performer=cached.performer or None,
            duration=int(cached.duration or 0) or None,
            caption=make_caption(None, signature),
        )
        await record_download("music")
        return
    with tempfile.TemporaryDirectory(prefix="melody-ai-audio-") as directory:
        action_task = asyncio.create_task(_upload_action_loop(bot, chat_id))
        try:
            path, info = await downloader.download_track(result, directory)
        finally:
            action_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await action_task
        title = str(info.get("title") or result.get("title") or "Audio")[:64]
        performer = str(info.get("performer") or info.get("uploader") or result.get("performer") or "")[:64]
        try:
            duration = int(info.get("duration") or result.get("duration") or 0)
        except (TypeError, ValueError):
            duration = 0
        thumbnail = await downloader.prepare_thumbnail(result.get("thumbnail") or info.get("thumbnail"), directory)
        sent = await bot.send_audio(
            chat_id=chat_id,
            audio=FSInputFile(path),
            title=title,
            performer=performer or None,
            duration=duration or None,
            thumbnail=FSInputFile(thumbnail) if thumbnail else None,
            caption=make_caption(None, signature),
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


@router.message(F.text == "📱 MINI APP")
async def ai_menu_miniapp(message: Message) -> None:
    base_url = (
        _config.webhook_base_url.rstrip("/")
        if _config.webhook_base_url
        else "https://melody-music-station-bot.onrender.com"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🎵 Mini Appni ochish",
                    web_app=WebAppInfo(url=f"{base_url}/app?v=ny2026"),
                )
            ]
        ]
    )
    await message.answer(
        "📱 <b>Mini App</b>\n\nSaqlangan musiqalar, AI qidiruv va toza MP3 shu yerda.",
        reply_markup=markup,
    )


@router.message(F.text.in_({"🎵 MUSIC SEARCH", "🎵 Musiqa qidirish"}))
async def ai_menu_search(message: Message) -> None:
    await message.answer("🎵 Qo'shiq nomi, ijrochi yoki kayfiyat yozing — men eng mos natijalarni topaman.")


@router.message(F.text.in_({"🤖 AI MUSIC ASSISTANT", "🤖 AI yordamchi"}))
async def ai_menu_assistant(message: Message) -> None:
    if not await _require_ai_access_message(message):
        return
    await message.answer(
        "🤖 <b>AI Music Assistant</b>\n\nBugun qanday musiqa eshitsam bo'ladi? Kayfiyatni tanlang yoki shunchaki yozing: “mashinada eshitishga zo'r musiqa”, “romantik playlist”, “Sevara Nazar qo'shiqlari”.",
        reply_markup=ai_mood_keyboard("recommend"),
    )


@router.message(F.text.in_({"✨ AI RECOMMENDATIONS", "✨ AI tavsiyalar"}))
async def ai_menu_recommendations(message: Message) -> None:
    if not await _require_ai_access_message(message):
        return
    await message.answer(
        "✨ <b>AI Recommendations</b>\n\nKayfiyat yoki janrni tanlang — haqiqiy katalogdan mos qo'shiqlarni tavsiya qilaman.",
        reply_markup=ai_mood_keyboard("recommend"),
    )


@router.message(F.text.in_({"🎧 AUDIO RECOGNITION", "🎧 Audio aniqlash"}))
async def ai_menu_recognition(message: Message) -> None:
    enabled = str(await get_setting("recognition_enabled", "1") or "1") == "1"
    if not enabled and message.from_user and message.from_user.id != _config.admin_id:
        await message.answer("🎧 Audio recognition vaqtincha o'chirilgan.")
        return
    await message.answer(
        "🎧 <b>Audio Recognition</b>\n\n"
        f"Provayder: <b>{esc(recognition_provider_name())}</b>\n\n"
        "Qo'shiq parchasi bo'lgan audio, voice, video, video_note yoki dumaloq videoni yuboring — nomini aniqlab, o'xshash ro'yxatni chiqaraman. "
        "Fayl vaqtincha qayta ishlanadi va darhol o'chiriladi."
    )


@router.message(F.text.in_({"📀 AI PLAYLIST CREATOR", "📀 AI playlist"}))
async def ai_menu_playlist(message: Message) -> None:
    if not await _require_ai_access_message(message):
        return
    await message.answer(
        "📀 <b>AI Playlist Creator</b>\n\nKayfiyatni tanlang yoki yozing: “10 ta driving qo‘shiq”, “20 relaxing songs”, “o‘zbek hits playlist”.",
        reply_markup=ai_mood_keyboard("playlist"),
    )


@router.message(F.text.in_({"❤️ FAVORITES", "❤️ Sevimlilar"}))
async def ai_menu_favorites(message: Message) -> None:
    favorites = await get_favorites(message.from_user.id, limit=10)
    if not favorites:
        await message.answer("❤️ Hozircha sevimlilar yo'q.\n\nQo'shiqni topib, yuborilgach ❤️ Saqlash tugmasini bosing.")
        return
    lines = ["❤️ <b>Sevimlilar</b>", ""]
    for index, favorite in enumerate(favorites, start=1):
        label = favorite.title
        if favorite.performer and favorite.performer.lower() not in label.lower():
            label = f"{label} - {favorite.performer}"
        lines.append(f"<b>{index}.</b> {esc(label)} <b>{format_duration(favorite.duration)}</b>")
    await message.answer(
        "\n".join(lines),
        reply_markup=favorites_keyboard([int(item.id) for item in favorites]),
    )


@router.message(F.text.in_({"🕘 SEARCH HISTORY", "🕘 Tarix"}))
async def ai_menu_history(message: Message) -> None:
    history = await get_search_history(message.from_user.id, limit=10)
    if not history:
        await message.answer("🕘 Tarix bo'sh. Birinchi qidiruvni yozing.")
        return
    lines = ["🕘 <b>So‘nggi qidiruvlar</b>", ""]
    for index, item in enumerate(history, start=1):
        lines.append(f"<b>{index}.</b> {esc(item['query'])} — {int(item['results_count'])} natija")
    await message.answer("\n".join(lines))


@router.message(F.text.in_({"⚙️ SETTINGS", "⚙️ Sozlamalar"}))
async def ai_menu_settings(message: Message) -> None:
    preference = await get_user_preference(message.from_user.id)
    current = preference.get("language") or "avto"
    await message.answer(
        f"⚙️ <b>Sozlamalar</b>\n\nTil: <b>{esc(current)}</b>\n\nTilni tanlang yoki tarixni tozalang.",
        reply_markup=user_settings_keyboard(str(current)),
    )


async def _mood_results(mode: str, mood: str, user_id: int) -> tuple[list[dict], AIIntent]:
    query = MOOD_QUERIES.get(mood, "popular music")
    intent = parse_intent_heuristic(query)
    intent.intent = "playlist" if mode == "playlist" else "recommend"
    intent.mood = mood
    intent.count = 10
    intent.queries = [query]
    if mode == "playlist":
        from bot.services.music_search import search_music_intelligent

        results, parsed = await search_music_intelligent(query, user_id=user_id, intent=intent)
        return results, parsed
    results, parsed = await get_recommendations(query, user_id=user_id, intent=intent)
    return results, parsed


@router.callback_query(F.data.startswith("ai:mood:"))
async def ai_mood_callback(callback: CallbackQuery, bot: Bot) -> None:
    mood = (callback.data or "").rsplit(":", 1)[-1]
    if not await _require_ai_access_callback(callback):
        return
    await callback.answer()
    if callback.message is None:
        return
    wait_message = await callback.message.answer("⏳")
    try:
        results, parsed = await _mood_results("recommend", mood, callback.from_user.id)
        if not results:
            await callback.message.answer("❌ Mos musiqa topilmadi. Boshqa kayfiyat tanlab ko'ring.")
            return
        await send_music_results(
            bot=bot,
            chat_id=callback.message.chat.id,
            user_id=callback.from_user.id,
            query=parsed.mood or mood,
            results=results,
            source="ai",
        )
    except Exception as exc:
        logger.exception("AI mood recommendations failed: %s", exc)
        await callback.message.answer("❌ Tavsiyalarda xatolik yuz berdi.")
    finally:
        await safe_delete(wait_message)


@router.callback_query(F.data.startswith("pl:mood:"))
async def ai_playlist_mood_callback(callback: CallbackQuery, bot: Bot) -> None:
    mood = (callback.data or "").rsplit(":", 1)[-1]
    if not await _require_ai_access_callback(callback):
        return
    await callback.answer()
    if callback.message is None:
        return
    wait_message = await callback.message.answer("⏳")
    try:
        query = MOOD_QUERIES.get(mood, "popular music")
        intent = parse_intent_heuristic(query)
        intent.intent = "playlist"
        intent.mood = mood
        intent.count = 10
        intent.queries = [query]
        playlist, tracks, _parsed = await create_ai_playlist(query, user_id=callback.from_user.id, intent=intent)
        await callback.bot.send_message(
            callback.message.chat.id,
            format_playlist_text(playlist, tracks),
            reply_markup=playlist_controls_keyboard(int(playlist.id), 1, len(tracks)),
        )
    except Exception as exc:
        logger.exception("AI playlist mood failed: %s", exc)
        await callback.message.answer("❌ Playlist yaratishda xatolik yuz berdi.")
    finally:
        await safe_delete(wait_message)


async def _owned_playlist(callback: CallbackQuery):
    parts = (callback.data or "").split(":")
    try:
        playlist_id = int(parts[2])
    except (IndexError, ValueError):
        await callback.answer("❌ Playlist topilmadi.", show_alert=True)
        return None, []
    playlist = await get_playlist(playlist_id, callback.from_user.id)
    if playlist is None:
        await callback.answer("❌ Playlist topilmadi.", show_alert=True)
        return None, []
    tracks = await get_playlist_tracks(playlist_id)
    return playlist, tracks


def _track_at_position(tracks: list, position: int):
    for track in tracks:
        if int(track.position) == int(position):
            return track
    return tracks[0] if tracks else None


@router.callback_query(F.data.startswith("pl:open:"))
async def playlist_open(callback: CallbackQuery, bot: Bot) -> None:
    playlist, tracks = await _owned_playlist(callback)
    if playlist is None:
        return
    parts = (callback.data or "").split(":")
    try:
        position = int(parts[3])
    except (IndexError, ValueError):
        position = 1
    track = _track_at_position(tracks, position)
    if track is None:
        await callback.answer("❌ Playlist bo'sh.", show_alert=True)
        return
    await callback.answer()
    if callback.message is None:
        return
    wait_message = await callback.message.answer("⏳")
    try:
        await _play_result(bot, callback.message.chat.id, dict(track.result_json or {}))
    except Exception as exc:
        logger.exception("Playlist play failed: %s", exc)
        await callback.message.answer("❌ Trekni yuborib bo'lmadi.")
    finally:
        await safe_delete(wait_message)


@router.callback_query(F.data.startswith("pl:next:") | F.data.startswith("pl:prev:"))
async def playlist_nav(callback: CallbackQuery) -> None:
    playlist, tracks = await _owned_playlist(callback)
    if playlist is None:
        return
    parts = (callback.data or "").split(":")
    try:
        position = int(parts[3])
    except (IndexError, ValueError):
        position = 1
    if not tracks:
        await callback.answer("❌ Playlist bo'sh.", show_alert=True)
        return
    if parts[1] == "next":
        new_position = position + 1 if position < len(tracks) else 1
    else:
        new_position = position - 1 if position > 1 else len(tracks)
    await callback.answer()
    if callback.message is not None:
        await safe_edit_text(
            callback.message,
            format_playlist_text(playlist, tracks),
            reply_markup=playlist_controls_keyboard(int(playlist.id), new_position, len(tracks)),
        )


@router.callback_query(F.data.startswith("pl:shuffle:"))
async def playlist_shuffle(callback: CallbackQuery) -> None:
    playlist, _tracks = await _owned_playlist(callback)
    if playlist is None:
        return
    await shuffle_playlist(int(playlist.id))
    tracks = await get_playlist_tracks(int(playlist.id))
    await callback.answer("🔀 Aralashtirildi")
    if callback.message is not None:
        await safe_edit_text(
            callback.message,
            format_playlist_text(playlist, tracks),
            reply_markup=playlist_controls_keyboard(int(playlist.id), 1, len(tracks)),
        )


@router.callback_query(F.data.startswith("pl:remove:"))
async def playlist_remove(callback: CallbackQuery) -> None:
    playlist, _tracks = await _owned_playlist(callback)
    if playlist is None:
        return
    parts = (callback.data or "").split(":")
    try:
        position = int(parts[3])
    except (IndexError, ValueError):
        position = 1
    removed = await remove_playlist_track(int(playlist.id), position)
    tracks = await get_playlist_tracks(int(playlist.id))
    await callback.answer("O'chirildi!" if removed else "❌ Trek topilmadi.", show_alert=not removed)
    if callback.message is not None:
        await safe_edit_text(
            callback.message,
            format_playlist_text(playlist, tracks),
            reply_markup=playlist_controls_keyboard(int(playlist.id), 1, len(tracks)),
        )


@router.callback_query(F.data.startswith("pl:save:"))
async def playlist_save(callback: CallbackQuery) -> None:
    playlist, tracks = await _owned_playlist(callback)
    if playlist is None:
        return
    for track in tracks:
        await add_favorite(callback.from_user.id, dict(track.result_json or {}))
    await callback.answer("💾 Saqlandi va sevimlilarga qo‘shildi", show_alert=True)


@router.callback_query(F.data.startswith("pl:share:"))
async def playlist_share(callback: CallbackQuery, bot: Bot) -> None:
    playlist, tracks = await _owned_playlist(callback)
    if playlist is None:
        return
    await callback.answer()
    chat_id = callback.message.chat.id if callback.message is not None else callback.from_user.id
    await bot.send_message(chat_id, format_playlist_text(playlist, tracks))


@router.callback_query(F.data.startswith("fav:add:"))
async def favorite_add(callback: CallbackQuery) -> None:
    parts = (callback.data or "").split(":")
    if len(parts) < 4:
        await callback.answer("❌ Noto'g'ri so'rov.", show_alert=True)
        return
    session_id, raw_index = parts[2], parts[3]
    stored = await get_owned_session(session_id, callback.from_user.id, "music")
    if stored is None:
        await callback.answer("❌ Qidiruv eskirgan.", show_alert=True)
        return
    try:
        index = int(raw_index)
    except ValueError:
        await callback.answer("❌ Noto'g'ri tanlov.", show_alert=True)
        return
    results = list((stored.data or {}).get("results") or [])
    page = int((stored.data or {}).get("page") or 0)
    global_index = page * 10 + (index - 1)
    if global_index < 0 or global_index >= len(results):
        await callback.answer("❌ Trek topilmadi.", show_alert=True)
        return
    await add_favorite(callback.from_user.id, results[global_index])
    await callback.answer("❤️ Saqlandi!", show_alert=True)


@router.callback_query(F.data.startswith("fav:play:"))
async def favorite_play(callback: CallbackQuery, bot: Bot) -> None:
    raw_id = (callback.data or "").rsplit(":", 1)[-1]
    try:
        favorite_id = int(raw_id)
    except ValueError:
        await callback.answer("❌ Noto'g'ri so'rov.", show_alert=True)
        return
    favorite = await get_favorite(favorite_id, callback.from_user.id)
    if favorite is None:
        await callback.answer("❌ Sevimli topilmadi.", show_alert=True)
        return
    await callback.answer()
    if callback.message is None:
        return
    wait_message = await callback.message.answer("⏳")
    try:
        await _play_result(bot, callback.message.chat.id, dict(favorite.result_json or {}))
    except Exception as exc:
        logger.exception("Favorite play failed: %s", exc)
        await callback.message.answer("❌ Trekni yuborib bo'lmadi.")
    finally:
        await safe_delete(wait_message)


@router.callback_query(F.data.startswith("set:lang:"))
async def settings_language(callback: CallbackQuery) -> None:
    language = (callback.data or "").rsplit(":", 1)[-1]
    if language not in ("uz", "ru", "en"):
        await callback.answer("❌ Noto'g'ri til.", show_alert=True)
        return
    await upsert_user_preference(callback.from_user.id, language=language)
    await callback.answer("✅ Til saqlandi")
    if callback.message is not None:
        await safe_edit_text(
            callback.message,
            f"⚙️ <b>Sozlamalar</b>\n\nTil: <b>{esc(language)}</b>",
            reply_markup=user_settings_keyboard(language),
        )


@router.callback_query(F.data == "set:clear_history")
async def settings_clear_history(callback: CallbackQuery) -> None:
    deleted = await clear_search_history(callback.from_user.id)
    await callback.answer(f"🧹 {deleted} ta yozuv tozalandi", show_alert=True)


@router.callback_query(F.data == "ai:pay:send")
async def ai_payment_send_instruction(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.set_state(AIStates.waiting_ai_receipt)
    if callback.message is not None:
        await callback.bot.send_message(
            callback.message.chat.id,
            f"🧾 <b>AI rejim: {AI_PRICE_UZS} so‘m / 1 oy</b>\n\n"
            "To‘lov chekini rasm yoki fayl qilib shu yerga yuboring. "
            "Admin tasdiqlagach AI rejim 1 oyga ochiladi.",
        )


@router.message(StateFilter(AIStates.waiting_ai_receipt), F.photo | F.document)
async def ai_receipt_received(message: Message, bot: Bot, state: FSMContext) -> None:
    file_id = ""
    if message.photo:
        file_id = message.photo[-1].file_id
    elif message.document is not None:
        file_id = message.document.file_id
    if not file_id:
        await message.answer("❌ Chek fayli topilmadi. Rasm yoki fayl yuboring.")
        return
    payment = await create_ai_payment(
        user_id=message.from_user.id,
        amount=AI_PRICE_UZS,
        receipt_file_id=file_id,
        receipt_message_id=message.message_id,
    )
    await state.clear()
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Tasdiqlash", callback_data=f"ai:pay:approve:{payment.id}"),
                InlineKeyboardButton(text="❌ Rad etish", callback_data=f"ai:pay:reject:{payment.id}"),
            ]
        ]
    )
    caption = (
        "🧾 <b>AI to‘lov cheki</b>\n\n"
        f"ID: <code>{payment.id}</code>\n"
        f"Foydalanuvchi: <code>{message.from_user.id}</code>\n"
        f"@{esc(message.from_user.username or '')}\n"
        f"Summa: <b>{AI_PRICE_UZS} so‘m</b>"
    )
    try:
        await bot.copy_message(
            chat_id=_config.admin_id,
            from_chat_id=message.chat.id,
            message_id=message.message_id,
            caption=caption,
            reply_markup=markup,
        )
    except Exception as exc:
        logger.debug("Receipt copy to admin failed, sending text notice: %s", exc)
        await bot.send_message(_config.admin_id, caption, reply_markup=markup)
    await message.answer("✅ Chek qabul qilindi. Admin tasdiqlagach AI rejim 1 oyga ochiladi.")


@router.callback_query(F.data.startswith("ai:pay:approve:") | F.data.startswith("ai:pay:reject:"))
async def ai_payment_decide(callback: CallbackQuery, bot: Bot) -> None:
    if callback.from_user.id != _config.admin_id:
        await callback.answer("⛔️ Ruxsat yo‘q.", show_alert=True)
        return
    parts = (callback.data or "").split(":")
    if len(parts) < 4:
        await callback.answer("❌ Noto‘g‘ri so‘rov.", show_alert=True)
        return
    action = parts[2]
    try:
        payment_id = int(parts[3])
    except ValueError:
        await callback.answer("❌ Noto‘g‘ri so‘rov.", show_alert=True)
        return
    approved = action == "approve"
    payment = await decide_ai_payment(
        payment_id,
        approved=approved,
        decided_by=callback.from_user.id,
        days=AI_SUBSCRIPTION_DAYS,
    )
    if payment is None:
        await callback.answer("❌ To‘lov topilmadi.", show_alert=True)
        return
    await callback.answer("✅ Tasdiqlandi" if approved else "❌ Rad etildi", show_alert=True)
    if approved:
        await bot.send_message(
            payment.user_id,
            f"✅ <b>AI rejim yoqildi!</b>\n\nAI obuna {AI_SUBSCRIPTION_DAYS} kunga faollashtirildi. Endi AI Assistant, Recommendations va Playlist ishlatishingiz mumkin.",
        )
        status_text = "✅ Tasdiqlandi — foydalanuvchiga AI 1 oyga yoqildi."
    else:
        await bot.send_message(
            payment.user_id,
            "❌ <b>AI to‘lov cheki rad etildi.</b>\n\nIltimos, to‘lovni tekshirib qayta yuboring.",
        )
        status_text = "❌ Rad etildi — foydalanuvchiga xabar yuborildi."
    if callback.message is not None:
        await safe_edit_text(callback.message, status_text)
    _ = await get_ai_payment(payment_id)

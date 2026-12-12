from __future__ import annotations

import csv
import json
import logging
import os
import sqlite3
import tempfile
import urllib.parse
import zipfile
from datetime import datetime
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import BaseFilter, Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from bot.config import load_config
from bot.constants import (
    ADMIN_MENU_TEXTS,
    ADMIN_TEXT_AUTO_OFF,
    ADMIN_TEXT_AUTO_ON,
    ADMIN_TEXT_BROADCAST_MENU,
    ADMIN_TEXT_CANCEL,
    ADMIN_TEXT_PANEL,
    ADMIN_TEXT_STATS,
    SETTING_AI_ENABLED,
    SETTING_CAPTION_AD,
    SETTING_MUSIC_SEARCH_ENABLED,
    SETTING_RECOGNITION_ENABLED,
)
from bot.database import (
    add_channel,
    bump_sub_version,
    delete_all_channels,
    delete_channel,
    delete_setting,
    dump_all_tables,
    get_ai_stats,
    get_channels,
    get_known_chat,
    get_known_chats,
    get_pending_ai_payments,
    get_setting,
    get_stats,
    get_user_ids,
    get_user_rows,
    set_setting,
    sqlite_database_path,
    upsert_known_chat,
)
from bot.filters import AdminFilter
from bot.keyboards import (
    admin_panel_keyboard,
    admin_reply_keyboard,
    back_to_admin_keyboard,
    broadcast_buttons_prompt_keyboard,
    broadcast_preview_keyboard,
    broadcast_type_keyboard,
    cancel_to_admin_keyboard,
    cookies_keyboard,
    promo_keyboard,
    signature_keyboard,
    subscription_manage_keyboard,
    subscription_type_keyboard,
)
from bot.services.broadcast import (
    copy_message_to_users,
    run_broadcast,
    send_hourly_promo,
)
from bot.services.cache_service import clear_all_caches
from bot.services.subscriptions import bot_is_admin_for_channel
from bot.states import BroadcastStates, SettingsStates, SubscriptionStates
from bot.utils import esc, human_size, parse_button_lines, safe_delete, utcnow

logger = logging.getLogger(__name__)
router = Router(name="admin")
router.message.filter(AdminFilter())
router.callback_query.filter(AdminFilter())

_config = load_config()
ADMIN_PANEL_TEXT = "🛠 <b>Admin panel</b>\n\nBo'limni tanlang:"


class AutoBroadcastFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        user = getattr(message, "from_user", None)
        if user is None or user.id != _config.admin_id:
            return False
        chat = getattr(message, "chat", None)
        if chat is None or getattr(chat, "type", None) != "private":
            return False
        text = getattr(message, "text", None)
        if isinstance(text, str) and (text in ADMIN_MENU_TEXTS or text.startswith("/")):
            return False
        mode = await get_setting("auto_broadcast_mode", "0")
        return str(mode or "0") == "1"


async def _edit(callback: CallbackQuery, text: str, markup=None) -> None:
    if callback.message is not None:
        try:
            await callback.message.edit_text(text, reply_markup=markup)
            return
        except TelegramBadRequest:
            logger.debug("Admin edit not changed or not editable")
        except Exception as exc:
            logger.debug("Admin edit failed: %s", exc)
    try:
        await callback.bot.send_message(callback.from_user.id, text, reply_markup=markup)
    except Exception as exc:
        logger.debug("Admin send fallback failed: %s", exc)


def _buttons_markup(buttons: list[dict] | None) -> InlineKeyboardMarkup | None:
    if not buttons:
        return None
    rows = [
        [InlineKeyboardButton(text=str(item["text"]), url=str(item["url"]))]
        for item in buttons
        if item.get("text") and item.get("url")
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


def _subscriptions_text(
    channels: list,
    known_chats: list | None = None,
    admin_statuses: dict[int, bool | None] | None = None,
) -> str:
    statuses = admin_statuses or {}
    lines = ["🔐 <b>Majburiy obunalar</b>", ""]
    if not channels:
        lines.append("Hozircha kanal/guruh/link qo'shilmagan.")
    else:
        for index, channel in enumerate(channels, start=1):
            icon = "👥" if channel.chat_type in ("group", "supergroup") else "📢"
            if not channel.check_member:
                icon = "🔗"
            is_checkable = channel.check_member or channel.chat_type in ("channel", "group", "supergroup")
            status = "✅ tekshiriladi" if is_checkable else "tekshiruvsiz"
            if statuses.get(channel.id) is False:
                status += " ⚠️ bot admin emas"
            lines.append(f"{index}. {icon} <b>{esc(channel.title)}</b> — {status}")
        lines.append("")
        lines.append("O'chirish uchun kanal tugmasini bosing.")
    if known_chats:
        lines.append("")
        lines.append("Bot admin bo'lgan tayyor joylar:")
        for known in known_chats[:15]:
            lines.append(f"• {esc(known.title or known.chat_id)}")
    return "\n".join(lines)


async def _show_subscription_list(
    *,
    bot: Bot,
    chat_id: int,
    callback: CallbackQuery | None = None,
) -> None:
    channels = await get_channels()
    known_chats = await get_known_chats()
    added_ids = {str(channel.chat_id) for channel in channels if channel.chat_id}
    admin_statuses: dict[int, bool | None] = {}
    for channel in channels:
        if channel.check_member or channel.chat_type in ("channel", "group", "supergroup"):
            admin_statuses[channel.id] = await bot_is_admin_for_channel(bot, channel)
    text = _subscriptions_text(channels, known_chats, admin_statuses)
    markup = subscription_manage_keyboard(channels, known_chats, added_ids)
    if callback is not None:
        await _edit(callback, text, markup)
    else:
        await bot.send_message(chat_id, text, reply_markup=markup)


def _cookies_status_text() -> str:
    path = _config.cookies_path
    if not path.exists() or path.stat().st_size == 0:
        return (
            "🍪 <b>cookies.txt</b>\n\n"
            "Holat: ❌ mavjud emas\n\n"
            "YouTube va Instagram uchun cookies faylini yuklang."
        )
    stat = path.stat()
    modified = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
    return (
        "🍪 <b>cookies.txt</b>\n\n"
        "Holat: ✅ mavjud\n"
        f"Hajm: <b>{human_size(stat.st_size)}</b>\n"
        f"Yangilangan: <b>{esc(modified)}</b>"
    )


def _normalize_chat_reference(raw: str) -> str | None:
    value = raw.strip()
    if value.startswith(("https://t.me/", "http://t.me/")):
        tail = value.split("t.me/", 1)[1].split("?", 1)[0].split("/", 1)[0]
        if not tail or tail.startswith("+") or tail == "joinchat":
            return None
        return f"@{tail}"
    if value.startswith("@"):
        return value
    if value.lstrip("-").isdigit():
        return value
    return None


async def _invite_link_for(bot: Bot, chat) -> str | None:
    username = getattr(chat, "username", None)
    if username:
        return f"https://t.me/{username}"
    try:
        return await bot.create_chat_invite_link(chat.id)
    except Exception as exc:
        logger.debug("Invite link creation failed for %s: %s", chat.id, exc)
        return None


async def _save_known(bot: Bot, chat):
    return await upsert_known_chat(
        chat_id=str(chat.id),
        title=str(getattr(chat, "title", None) or getattr(chat, "username", None) or chat.id),
        username=getattr(chat, "username", None),
        chat_type=str(getattr(chat, "type", "channel")),
        invite_link=await _invite_link_for(bot, chat),
    )


async def _stats_text() -> str:
    stats = await get_stats()
    return (
        "📊 <b>Statistika</b>\n\n"
        f"👥 Jami foydalanuvchilar: <b>{stats['total_users']}</b>\n"
        f"🟢 Faol: <b>{stats['active_users']}</b>\n"
        f"🔴 Bloklaganlar: <b>{stats['blocked_users']}</b>\n"
        f"🆕 Oxirgi 24 soat: <b>{stats['joined_24h']}</b>\n"
        f"📅 Oxirgi 7 kun: <b>{stats['joined_7d']}</b>\n"
        f"⬇️ Jami yuklamalar: <b>{stats['downloads']}</b>\n"
        f"🎵 Musiqa: <b>{stats['downloads_music']}</b>\n"
        f"🎬 Video: <b>{stats['downloads_video']}</b>\n"
        f"🎤 Shazam: <b>{stats['downloads_shazam']}</b>\n"
        f"🎵 Keshlangan treklar: <b>{stats['cached_tracks']}</b>\n"
        f"🎬 Keshlangan mediyalar: <b>{stats['cached_media']}</b>"
    )


async def _show_broadcast_preview(bot: Bot, chat_id: int, state: FSMContext) -> bool:
    data = await state.get_data()
    bc_type = data.get("bc_type")
    bc_chat_id = data.get("bc_chat_id")
    bc_message_id = data.get("bc_message_id")
    if not bc_type or not bc_chat_id or not bc_message_id:
        await bot.send_message(chat_id, "❌ Reklama xabari topilmadi. Qaytadan boshlang.")
        return False
    buttons = data.get("bc_buttons") or []
    markup = _buttons_markup(buttons)
    try:
        await bot.copy_message(
            chat_id=chat_id,
            from_chat_id=int(bc_chat_id),
            message_id=int(bc_message_id),
            reply_markup=markup,
        )
    except Exception as exc:
        logger.warning("Broadcast preview failed: %s", exc)
        await bot.send_message(
            chat_id,
            "❌ Reklama xabarini nusxalab bo'lmadi. Boshqa xabar yuborib ko'ring.",
        )
        return False
    users = await get_user_ids(active_only=True)
    if bc_type == "forward" and buttons:
        mode_text = "📄 Nusxa (copy) — tugmalar uchun"
    elif bc_type == "forward":
        mode_text = "🔁 Forward"
    else:
        mode_text = "📄 Nusxa (copy)"
    text = (
        "📣 <b>Reklama ko'rinishi</b>\n\n"
        f"Turi: <b>{mode_text}</b>\n"
        f"Qabul qiluvchilar: <b>{len(users)}</b>\n"
        f"Tugmalar: <b>{len(buttons)}</b>\n\n"
        "Yuborishni tasdiqlaysizmi?"
    )
    await bot.send_message(chat_id, text, reply_markup=broadcast_preview_keyboard())
    await state.set_state(BroadcastStates.preview)
    return True


def _sqlite_backup(source: Path, target: Path) -> None:
    src = sqlite3.connect(str(source), timeout=30)
    dst = sqlite3.connect(str(target), timeout=30)
    try:
        with dst:
            src.backup(dst)
    finally:
        src.close()
        dst.close()


@router.message(Command("admin"))
async def admin_command(message: Message, state: FSMContext) -> None:
    await state.clear()
    auto_on = str(await get_setting("auto_broadcast_mode", "0") or "0") == "1"
    await message.answer(
        ADMIN_PANEL_TEXT,
        reply_markup=admin_panel_keyboard(),
    )
    await message.answer("Admin menyu:", reply_markup=admin_reply_keyboard(auto_on=auto_on))


@router.message(F.text == ADMIN_TEXT_PANEL)
async def admin_reply_panel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(ADMIN_PANEL_TEXT, reply_markup=admin_panel_keyboard())


@router.message(F.text == ADMIN_TEXT_STATS)
async def admin_reply_stats(message: Message, state: FSMContext) -> None:
    await state.clear()
    auto_on = str(await get_setting("auto_broadcast_mode", "0") or "0") == "1"
    await message.answer(await _stats_text(), reply_markup=admin_reply_keyboard(auto_on=auto_on))


@router.message(F.text == ADMIN_TEXT_AUTO_OFF)
async def admin_auto_on(message: Message, state: FSMContext) -> None:
    await state.clear()
    await set_setting("auto_broadcast_mode", "1")
    await message.answer(
        "🔴 <b>Avto-Rassilka yoqildi.</b>\n\nEndi yozgan har qanday xabaringiz darhol hammaga ketadi.",
        reply_markup=admin_reply_keyboard(auto_on=True),
    )


@router.message(F.text == ADMIN_TEXT_AUTO_ON)
async def admin_auto_off(message: Message, state: FSMContext) -> None:
    await state.clear()
    await set_setting("auto_broadcast_mode", "0")
    await message.answer(
        "🟢 <b>Avto-Rassilka o'chirildi.</b>\n\nEndi botdan odatiy rejimda foydalanishingiz mumkin.",
        reply_markup=admin_reply_keyboard(auto_on=False),
    )


@router.message(F.text == ADMIN_TEXT_BROADCAST_MENU)
async def admin_reply_broadcast_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(BroadcastStates.waiting_message)
    await state.update_data(bc_type="copy", bc_buttons=[], bc_instant="1")
    await message.answer(
        "📢 <b>Xabaringizni yuboring — darhol hammaga ketadi:</b>",
        reply_markup=cancel_to_admin_keyboard(),
    )


@router.message(F.text == ADMIN_TEXT_CANCEL)
async def admin_reply_cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    auto_on = str(await get_setting("auto_broadcast_mode", "0") or "0") == "1"
    await message.answer(
        "❌ Bekor qilindi.",
        reply_markup=admin_reply_keyboard(auto_on=auto_on),
    )


@router.callback_query(F.data == "adm:home")
async def admin_home(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _edit(callback, ADMIN_PANEL_TEXT, admin_panel_keyboard())
    await callback.answer()


@router.callback_query(F.data == "adm:stats")
async def admin_stats(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _edit(callback, await _stats_text(), back_to_admin_keyboard())
    await callback.answer()


@router.callback_query(F.data == "adm:promo")
async def admin_promo(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    enabled = str(await get_setting("hourly_promo_enabled", "1") or "1") == "1"
    text = (
        "⏰ <b>Soatlik reklama</b>\n\n"
        f"Holat: <b>{'ON' if enabled else 'OFF'}</b>\n\n"
        "Har 1 soatda faol foydalanuvchilarga reklama xizmati e'loni yuboriladi."
    )
    await _edit(callback, text, promo_keyboard(enabled))
    await callback.answer()


@router.callback_query(F.data == "adm:promo:toggle")
async def admin_promo_toggle(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    current = str(await get_setting("hourly_promo_enabled", "1") or "1") == "1"
    new_value = "0" if current else "1"
    await set_setting("hourly_promo_enabled", new_value)
    enabled = new_value == "1"
    text = (
        "⏰ <b>Soatlik reklama</b>\n\n"
        f"Holat: <b>{'ON' if enabled else 'OFF'}</b>\n\n"
        "Har 1 soatda faol foydalanuvchilarga reklama xizmati e'loni yuboriladi."
    )
    await _edit(callback, text, promo_keyboard(enabled))
    await callback.answer("Saqlandi ✅")


@router.callback_query(F.data == "adm:promo:test")
async def admin_promo_test(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer("🧪 Test yuborilmoqda...")
    result = await send_hourly_promo(callback.bot, only_admin=True)
    enabled = str(await get_setting("hourly_promo_enabled", "1") or "1") == "1"
    text = (
        "🧪 <b>Soatlik reklama testi</b>\n\n"
        f"Yuborildi: <b>{result['sent']}</b>\n"
        f"Xatolik: <b>{result['failed']}</b>"
    )
    await _edit(callback, text, promo_keyboard(enabled))


@router.callback_query(F.data == "adm:bc")
async def admin_broadcast_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    text = (
        "📢 <b>Hammaga xabar yuborish</b>\n\n"
        "Reklama turini tanlang:\n\n"
        "📄 <b>Nusxa</b> — forwarded yozuvisiz toza reklama.\n"
        "🔁 <b>Forward</b> — prosmotr yig'ish uchun."
    )
    await _edit(callback, text, broadcast_type_keyboard())
    await callback.answer()


@router.callback_query(F.data.in_({"adm:bc:copy", "adm:bc:fwd"}))
async def admin_broadcast_type(callback: CallbackQuery, state: FSMContext) -> None:
    mode = "forward" if callback.data == "adm:bc:fwd" else "copy"
    await state.clear()
    await state.set_state(BroadcastStates.waiting_message)
    await state.update_data(bc_type=mode, bc_buttons=[], bc_instant="0")
    text = (
        "📢 <b>Reklama xabarini yuboring</b>\n\n"
        "Matn, rasm, video yoki audio yuborishingiz mumkin. "
        "Xabar qabul qilingach, tugmalar so'raladi."
    )
    await _edit(callback, text, cancel_to_admin_keyboard())
    await callback.answer()


@router.message(StateFilter(BroadcastStates.waiting_message))
async def admin_broadcast_receive(message: Message, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    if not data.get("bc_type"):
        await state.clear()
        await message.answer("❌ Reklama turi topilmadi. Qaytadan boshlang.")
        return
    if str(data.get("bc_instant") or "0") == "1":
        await state.clear()
        user_ids = await get_user_ids(active_only=True)
        if not user_ids:
            await message.answer("❌ Foydalanuvchilar topilmadi.")
            return
        wait_message = await message.answer("⏳")
        try:
            result = await copy_message_to_users(
                bot=bot,
                user_ids=user_ids,
                from_chat_id=message.chat.id,
                message_id=message.message_id,
            )
            await message.answer(
                f"✅ Xabar {result['sent']} ta foydalanuvchiga yetkazildi!",
                reply_markup=admin_reply_keyboard(auto_on=False),
            )
        finally:
            await safe_delete(wait_message)
        return
    await state.update_data(
        bc_chat_id=message.chat.id,
        bc_message_id=message.message_id,
    )
    await state.set_state(BroadcastStates.waiting_buttons)
    text = (
        "🔗 <b>Inline tugmalar</b>\n\n"
        "Xabar ostiga tugma qo'shish uchun quyidagi formatda yuboring:\n\n"
        "<code>Tugma matni - https://t.me/kanal</code>\n\n"
        "Har bir qator — alohida tugma. "
        "Tugmasiz davom etish uchun pastdagi tugmani bosing."
    )
    await message.answer(text, reply_markup=broadcast_buttons_prompt_keyboard())


@router.callback_query(F.data == "adm:bc:nobtn")
async def admin_broadcast_no_buttons(callback: CallbackQuery, state: FSMContext) -> None:
    if await state.get_state() != BroadcastStates.waiting_buttons.state:
        await callback.answer("❌ Bu qadam eskirgan.", show_alert=True)
        return
    await state.update_data(bc_buttons=[])
    await callback.answer()
    await _edit(callback, "⏳ Ko'rinish tayyorlanmoqda...")
    await _show_broadcast_preview(callback.bot, callback.from_user.id, state)


@router.message(StateFilter(BroadcastStates.waiting_buttons), F.text)
async def admin_broadcast_buttons(message: Message, state: FSMContext) -> None:
    try:
        buttons = parse_button_lines(message.text or "")
    except ValueError as exc:
        await message.answer(f"❌ {esc(exc)}")
        return
    await state.update_data(
        bc_buttons=[{"text": text, "url": url} for text, url in buttons]
    )
    await message.answer("⏳ Ko'rinish tayyorlanmoqda...")
    await _show_broadcast_preview(message.bot, message.chat.id, state)


@router.message(StateFilter(BroadcastStates.waiting_buttons))
async def admin_broadcast_buttons_wrong(message: Message) -> None:
    await message.answer(
        "❌ Matn yuboring yoki <b>⏭ Tugmasiz davom etish</b> tugmasini bosing."
    )


@router.callback_query(F.data == "adm:bc:go")
async def admin_broadcast_go(callback: CallbackQuery, state: FSMContext) -> None:
    if await state.get_state() != BroadcastStates.preview.state:
        await callback.answer("❌ Bu qadam eskirgan.", show_alert=True)
        return
    data = await state.get_data()
    bc_type = data.get("bc_type")
    bc_chat_id = data.get("bc_chat_id")
    bc_message_id = data.get("bc_message_id")
    if not bc_type or not bc_chat_id or not bc_message_id:
        await callback.answer("❌ Reklama topilmadi.", show_alert=True)
        await state.clear()
        return
    user_ids = await get_user_ids(active_only=True)
    if not user_ids:
        await callback.answer("❌ Foydalanuvchilar yo'q.", show_alert=True)
        await state.clear()
        await _edit(callback, "❌ Foydalanuvchilar topilmadi.", back_to_admin_keyboard())
        return
    await callback.answer("Yuborish boshlandi...")
    await state.clear()
    markup = _buttons_markup(data.get("bc_buttons") or [])

    async def progress(index: int, total: int, sent: int, blocked: int, failed: int) -> None:
        text = (
            "⏳ <b>Rassilka davom etmoqda...</b>\n\n"
            f"📨 {index}/{total}\n"
            f"✅ Yuborildi: {sent}\n"
            f"🚫 Bloklagan: {blocked}\n"
            f"❌ Xatolik: {failed}"
        )
        if callback.message is not None:
            try:
                await callback.message.edit_text(text)
            except Exception as exc:
                logger.debug("Broadcast progress edit failed: %s", exc)

    if callback.message is not None:
        try:
            await callback.message.edit_text("⏳ <b>Rassilka boshlandi...</b>")
        except Exception as exc:
            logger.debug("Broadcast start edit failed: %s", exc)

    result = await run_broadcast(
        bot=callback.bot,
        user_ids=user_ids,
        mode=str(bc_type),
        from_chat_id=int(bc_chat_id),
        message_id=int(bc_message_id),
        reply_markup=markup,
        progress=progress,
    )
    final_text = (
        "✅ <b>Rassilka yakunlandi</b>\n\n"
        f"👥 Jami: <b>{result['total']}</b>\n"
        f"✅ Yuborildi: <b>{result['sent']}</b>\n"
        f"🚫 Bloklagan: <b>{result['blocked']}</b>\n"
        f"❌ Xatolik: <b>{result['failed']}</b>"
    )
    if callback.message is not None:
        try:
            await callback.message.edit_text(final_text, reply_markup=back_to_admin_keyboard())
            return
        except Exception as exc:
            logger.debug("Broadcast final edit failed: %s", exc)
    await callback.bot.send_message(
        callback.from_user.id,
        final_text,
        reply_markup=back_to_admin_keyboard(),
    )


@router.callback_query(F.data == "adm:bc:cancel")
async def admin_broadcast_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _edit(callback, "❌ Rassilka bekor qilindi.", back_to_admin_keyboard())
    await callback.answer()


@router.callback_query(F.data == "adm:subs")
async def admin_subscriptions(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _show_subscription_list(
        bot=callback.bot,
        chat_id=callback.from_user.id,
        callback=callback,
    )
    await callback.answer()


@router.callback_query(F.data == "adm:sub:add")
async def admin_subscription_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    text = (
        "🔐 <b>Kanal / Guruh / Link qo'shish</b>\n\n"
        "📢 <b>Telegram kanal/guruh</b> — a'zolik jonli tekshiriladi.\n"
        "🔗 <b>Havolali homiy tugma</b> — Instagram yoki tashqi havola, tekshiruvsiz."
    )
    await _edit(callback, text, subscription_type_keyboard())
    await callback.answer()


@router.callback_query(F.data == "adm:sub:add:tg")
async def admin_subscription_add_telegram(callback: CallbackQuery, state: FSMContext) -> None:
    channels = await get_channels()
    if len(channels) >= 15:
        await callback.answer("❌ Ko'pi bilan 15 ta majburiy obuna qo'shish mumkin.", show_alert=True)
        return
    await state.clear()
    await state.set_state(SubscriptionStates.waiting_chat)
    text = (
        "📢 <b>Telegram kanal/guruh qo'shish</b>\n\n"
        "Quyidagilardan birini yuboring:\n"
        "• <code>@username</code>\n"
        "• <code>https://t.me/username</code>\n"
        "• <code>-100...</code> ID\n"
        "• kanal/guruhdan forward xabar\n"
        "• yopiq link yoki tashqi havola\n\n"
        "Bot admin bo'lgan joy avtomatik tekshiruvli qo'shiladi."
    )
    await _edit(callback, text, cancel_to_admin_keyboard())
    await callback.answer()


@router.callback_query(F.data == "adm:sub:add:link")
async def admin_subscription_add_link(callback: CallbackQuery, state: FSMContext) -> None:
    channels = await get_channels()
    if len(channels) >= 15:
        await callback.answer("❌ Ko'pi bilan 15 ta majburiy obuna qo'shish mumkin.", show_alert=True)
        return
    await state.clear()
    await state.set_state(SubscriptionStates.waiting_link_button)
    text = (
        "🔗 <b>Havolali homiy tugma</b>\n\n"
        "Quyidagi formatda yuboring:\n\n"
        "<code>Tugma matni - https://instagram.com/...</code>\n\n"
        "Bu tugma obuna ro'yxatida ko'rinadi, lekin a'zolik tekshirilmaydi."
    )
    await _edit(callback, text, cancel_to_admin_keyboard())
    await callback.answer()


async def _add_external_link(message: Message, state: FSMContext, title: str, url: str) -> None:
    channels = await get_channels()
    if any(channel.url == url for channel in channels):
        await message.answer("❌ Bu havola allaqachon qo'shilgan.")
        return
    await add_channel(
        title=title[:255],
        url=url,
        chat_id=None,
        chat_type="link",
        check_member=False,
    )
    await bump_sub_version()
    await state.clear()
    channels = await get_channels()
    known_chats = await get_known_chats()
    added_ids = {str(channel.chat_id) for channel in channels if channel.chat_id}
    await message.answer(
        f"✅ <b>{esc(title)}</b> qo'shildi.\n\n{_subscriptions_text(channels, known_chats)}",
        reply_markup=subscription_manage_keyboard(channels, known_chats, added_ids),
    )


async def _add_checked_chat(message: Message, state: FSMContext, known, url: str) -> None:
    channels = await get_channels()
    if any(str(channel.chat_id) == str(known.chat_id) for channel in channels):
        await message.answer("❌ Bu joy allaqachon qo'shilgan.")
        return
    title = known.title or str(known.chat_id)
    await add_channel(
        title=title[:255],
        url=url,
        chat_id=str(known.chat_id),
        chat_type=known.chat_type or "channel",
        check_member=True,
    )
    await state.clear()
    channels = await get_channels()
    known_chats = await get_known_chats()
    added_ids = {str(channel.chat_id) for channel in channels if channel.chat_id}
    await message.answer(
        f"✅ <b>{esc(title)}</b> majburiy obunaga qo'shildi.\n\n"
        f"{_subscriptions_text(channels, known_chats)}",
        reply_markup=subscription_manage_keyboard(channels, known_chats, added_ids),
    )


@router.message(StateFilter(SubscriptionStates.waiting_chat))
async def admin_subscription_chat(message: Message, state: FSMContext, bot: Bot) -> None:
    forwarded_chat = getattr(message, "forward_from_chat", None)
    if forwarded_chat is not None:
        known = await _save_known(bot, forwarded_chat)
        try:
            member = await bot.get_chat_member(forwarded_chat.id, bot.id)
            bot_is_admin = member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR)
        except Exception:
            bot_is_admin = False
        if not bot_is_admin:
            url = known.invite_link or (f"https://t.me/{known.username}" if known.username else f"https://t.me/c/{str(known.chat_id).removeprefix('-100')}")
            await _add_checked_chat(message, state, known, url)
            return
        await state.update_data(
            pending_chat_id=str(forwarded_chat.id),
            pending_title=str(known.title or forwarded_chat.id),
            pending_username=known.username or "",
            pending_chat_type=str(getattr(forwarded_chat, "type", "channel")),
        )
        await state.set_state(SubscriptionStates.waiting_link)
        await message.answer(
            "🔗 <b>Ulanish havolasi</b>\n\nKanal/guruh havolasini yuboring. Avtomatik uchun <code>-</code> yuboring.",
            reply_markup=cancel_to_admin_keyboard(),
        )
        return

    raw_text = (message.text or "").strip()
    lower_text = raw_text.lower()
    if raw_text.startswith(("https://t.me/+", "http://t.me/+", "https://t.me/joinchat/", "http://t.me/joinchat/")):
        host = urllib.parse.urlparse(raw_text).netloc or "Telegram link"
        await _add_external_link(message, state, host, raw_text)
        return
    if raw_text.startswith(("http://", "https://")) and _normalize_chat_reference(raw_text) is None:
        host = urllib.parse.urlparse(raw_text).netloc or "Havola"
        await _add_external_link(message, state, host, raw_text)
        return

    reference = _normalize_chat_reference(raw_text)
    if not reference:
        await message.answer("❌ Noto'g'ri format. @username, https://t.me/username, -100... ID, forward xabar yoki havola yuboring.")
        return
    try:
        chat = await bot.get_chat(reference)
    except Exception as exc:
        await message.answer(f"❌ Kanal/guruh topilmadi: <code>{esc(str(exc)[:200])}</code>")
        return
    if chat.type not in ("channel", "supergroup", "group"):
        await message.answer("❌ Bu kanal yoki guruh emas.")
        return
    known = await _save_known(bot, chat)
    channels = await get_channels()
    if any(str(channel.chat_id) == str(chat.id) for channel in channels):
        await message.answer("❌ Bu joy allaqachon qo'shilgan.")
        return
    try:
        member = await bot.get_chat_member(chat.id, bot.id)
        bot_is_admin = member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR)
    except Exception as exc:
        logger.debug("Bot admin check failed for %s: %s", chat.id, exc)
        bot_is_admin = False
    if not bot_is_admin:
        url = known.invite_link or (f"https://t.me/{known.username}" if known.username else raw_text if raw_text.startswith("http") else f"https://t.me/c/{str(chat.id).removeprefix('-100')}")
        await _add_checked_chat(message, state, known, url)
        return
    await state.update_data(
        pending_chat_id=str(chat.id),
        pending_title=str(known.title or chat.id),
        pending_username=known.username or "",
        pending_chat_type=str(chat.type),
    )
    await state.set_state(SubscriptionStates.waiting_link)
    await message.answer(
        "🔗 <b>Ulanish havolasi</b>\n\nKanal/guruh havolasini yuboring. Avtomatik uchun <code>-</code> yuboring.",
        reply_markup=cancel_to_admin_keyboard(),
    )
    _ = lower_text


@router.message(StateFilter(SubscriptionStates.waiting_link), F.text)
async def admin_subscription_link(message: Message, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    chat_id = str(data.get("pending_chat_id") or "")
    title = str(data.get("pending_title") or "")
    username = str(data.get("pending_username") or "")
    chat_type = str(data.get("pending_chat_type") or "channel")
    if not chat_id or not title:
        await state.clear()
        await message.answer("❌ Ma'lumotlar topilmadi. Qaytadan boshlang.")
        return
    raw = (message.text or "").strip()
    invite_link = ""
    if raw == "-":
        if username:
            invite_link = f"https://t.me/{username}"
        else:
            try:
                invite_link = await bot.create_chat_invite_link(int(chat_id))
            except Exception as exc:
                await message.answer(
                    f"❌ Avtomatik havola yaratib bo'lmadi: "
                    f"<code>{esc(str(exc)[:200])}</code>\n\n"
                    "Kanal/guruh havolasini qo'lda yuboring."
                )
                return
    else:
        if not raw.startswith(("http://", "https://")):
            await message.answer("❌ Havola http:// yoki https:// bilan boshlanishi kerak.")
            return
        invite_link = raw
    await add_channel(
        title=title,
        url=invite_link,
        chat_id=chat_id,
        chat_type=chat_type,
        check_member=True,
    )
    await state.clear()
    channels = await get_channels()
    known_chats = await get_known_chats()
    added_ids = {str(channel.chat_id) for channel in channels if channel.chat_id}
    await message.answer(
        f"✅ <b>{esc(title)}</b> qo'shildi.\n\n{_subscriptions_text(channels, known_chats)}",
        reply_markup=subscription_manage_keyboard(channels, known_chats, added_ids),
    )


@router.message(StateFilter(SubscriptionStates.waiting_link))
async def admin_subscription_link_wrong(message: Message) -> None:
    await message.answer("❌ Havola yuboring yoki avtomatik uchun <code>-</code> yuboring.")


@router.message(StateFilter(SubscriptionStates.waiting_link_button), F.text)
async def admin_subscription_link_button(message: Message, state: FSMContext) -> None:
    try:
        buttons = parse_button_lines(message.text or "")
    except ValueError as exc:
        await message.answer(f"❌ {esc(exc)}")
        return
    if len(buttons) != 1:
        await message.answer("❌ Faqat bitta tugma kiriting.")
        return
    title, url = buttons[0]
    await _add_external_link(message, state, title, url)


@router.message(StateFilter(SubscriptionStates.waiting_link_button))
async def admin_subscription_link_button_wrong(message: Message) -> None:
    await message.answer("❌ Matn yuboring. Format: <code>Tugma matni - https://...</code>")


@router.callback_query(F.data.startswith("adm:known:add:"))
async def admin_known_add(callback: CallbackQuery, state: FSMContext) -> None:
    chat_id = (callback.data or "").rsplit(":", 1)[-1]
    known = await get_known_chat(chat_id)
    if known is None:
        await callback.answer("❌ Bu joy topilmadi.", show_alert=True)
        return
    channels = await get_channels()
    if any(str(channel.chat_id) == str(known.chat_id) for channel in channels):
        await callback.answer("❌ Bu joy allaqachon qo'shilgan.", show_alert=True)
        return
    url = known.invite_link
    if not url:
        try:
            url = await callback.bot.create_chat_invite_link(int(known.chat_id))
        except Exception as exc:
            logger.debug("Known invite link failed: %s", exc)
            url = f"https://t.me/{known.username}" if known.username else ""
    if not url:
        await callback.answer("❌ Havola yaratib bo'lmadi.", show_alert=True)
        return
    await add_channel(
        title=known.title or known.chat_id,
        url=url,
        chat_id=str(known.chat_id),
        chat_type=known.chat_type or "channel",
        check_member=True,
    )
    await state.clear()
    await callback.answer("✅ Qo'shildi")
    await _show_subscription_list(
        bot=callback.bot,
        chat_id=callback.from_user.id,
        callback=callback,
    )


@router.callback_query(F.data == "adm:del_all")
async def admin_subscription_delete_all(callback: CallbackQuery, state: FSMContext) -> None:
    deleted_count = await delete_all_channels()
    if deleted_count:
        await bump_sub_version()
    await state.clear()
    await callback.answer("O'chirildi!", show_alert=False)
    await _show_subscription_list(
        bot=callback.bot,
        chat_id=callback.from_user.id,
        callback=callback,
    )


@router.callback_query(F.data.startswith("adm:del_ch:"))
@router.callback_query(F.data.startswith("adm:sub:del:"))
async def admin_subscription_delete(callback: CallbackQuery, state: FSMContext) -> None:
    raw_id = (callback.data or "").rsplit(":", 1)[-1]
    try:
        channel_id = int(raw_id)
    except ValueError:
        await callback.answer("❌ Noto'g'ri kanal.", show_alert=True)
        return
    deleted = await delete_channel(channel_id)
    if not deleted:
        await callback.answer("❌ Kanal topilmadi.", show_alert=True)
        return
    await bump_sub_version()
    await state.clear()
    await callback.answer("O'chirildi!", show_alert=False)
    await _show_subscription_list(
        bot=callback.bot,
        chat_id=callback.from_user.id,
        callback=callback,
    )


@router.callback_query(F.data == "adm:sign")
async def admin_signature(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    signature = await get_setting(SETTING_CAPTION_AD)
    shown = esc(signature) if signature else "o'rnatilmagan"
    text = (
        "📌 <b>Reklama imzosi (Caption)</b>\n\n"
        f"Joriy imzo:\n<code>{shown}</code>\n\n"
        "Bu matn har bir yuklangan media ostiga qo'shiladi."
    )
    await _edit(callback, text, signature_keyboard())
    await callback.answer()


@router.callback_query(F.data == "adm:sign:set")
async def admin_signature_set(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(SettingsStates.waiting_signature)
    await _edit(
        callback,
        "✏️ <b>Yangi imzo</b>\n\nImzo matnini yuboring (500 belgigacha).",
        cancel_to_admin_keyboard(),
    )
    await callback.answer()


@router.message(StateFilter(SettingsStates.waiting_signature), F.text)
async def admin_signature_receive(message: Message, state: FSMContext) -> None:
    signature = (message.text or "").strip()
    if not signature:
        await message.answer("❌ Imzo bo'sh bo'lmasligi kerak.")
        return
    if len(signature) > 500:
        await message.answer("❌ Imzo 500 belgidan oshmasligi kerak.")
        return
    await set_setting(SETTING_CAPTION_AD, signature)
    await state.clear()
    await message.answer(
        "✅ Reklama imzosi saqlandi.",
        reply_markup=back_to_admin_keyboard(),
    )


@router.message(StateFilter(SettingsStates.waiting_signature))
async def admin_signature_wrong(message: Message) -> None:
    await message.answer("❌ Imzo matnini yuboring.")


@router.callback_query(F.data == "adm:sign:clear")
async def admin_signature_clear(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await delete_setting(SETTING_CAPTION_AD)
    await _edit(callback, "🗑 Reklama imzosi o'chirildi.", back_to_admin_keyboard())
    await callback.answer()


@router.callback_query(F.data == "adm:cookies")
async def admin_cookies(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _edit(callback, _cookies_status_text(), cookies_keyboard())
    await callback.answer()


@router.callback_query(F.data == "adm:cookies:up")
async def admin_cookies_update(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(SettingsStates.waiting_cookies)
    text = (
        "🍪 <b>cookies.txt yangilash</b>\n\n"
        "Netscape formatidagi <code>.txt</code> faylni hujjat sifatida yuboring.\n"
        "Fayl hajmi 5 MB dan oshmasligi kerak."
    )
    await _edit(callback, text, cancel_to_admin_keyboard())
    await callback.answer()


@router.message(StateFilter(SettingsStates.waiting_cookies), F.document)
async def admin_cookies_receive(message: Message, state: FSMContext, bot: Bot) -> None:
    document = message.document
    if document is None:
        return
    filename = (document.file_name or "").lower()
    if not filename.endswith(".txt"):
        await message.answer("❌ Faqat .txt fayl yuboring.")
        return
    if (document.file_size or 0) > 5 * 1024 * 1024:
        await message.answer("❌ Fayl hajmi 5 MB dan oshmasligi kerak.")
        return
    try:
        with tempfile.TemporaryDirectory(prefix="melody-cookies-") as directory:
            temp_path = Path(directory) / "cookies.txt"
            await bot.download(document, destination=temp_path)
            if not temp_path.exists() or temp_path.stat().st_size == 0:
                await message.answer("❌ Fayl bo'sh.")
                return
            data = temp_path.read_bytes()
            if b"\x00" in data:
                await message.answer("❌ Fayl matn formatida emas.")
                return
            staging = _config.project_root / "cookies.txt.new"
            staging.write_bytes(data)
            os.replace(staging, _config.cookies_path)
    except Exception as exc:
        logger.exception("Cookies update failed: %s", exc)
        await message.answer("❌ cookies.txt faylini saqlashda xatolik yuz berdi.")
        return
    await state.clear()
    await message.answer(
        "✅ cookies.txt yangilandi.\n\n" + _cookies_status_text(),
        reply_markup=back_to_admin_keyboard(),
    )


@router.message(StateFilter(SettingsStates.waiting_cookies))
async def admin_cookies_wrong(message: Message) -> None:
    await message.answer("❌ cookies.txt faylini <code>.txt</code> hujjat sifatida yuboring.")


@router.callback_query(F.data == "adm:backup")
async def admin_backup(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer("Zahira tayyorlanmoqda...")
    wait_message = None
    if callback.message is not None:
        wait_message = await callback.message.answer("⏳")
    try:
        with tempfile.TemporaryDirectory(prefix="melody-backup-") as directory:
            workdir = Path(directory)
            users = await get_user_rows()
            csv_path = workdir / "users.csv"
            fieldnames = [
                "user_id",
                "full_name",
                "username",
                "is_active",
                "verified_sub_version",
                "created_at",
            ]
            with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
                writer = csv.DictWriter(handle, fieldnames=fieldnames)
                writer.writeheader()
                for row in users:
                    writer.writerow(
                        {
                            "user_id": row.get("user_id", row.get("id", "")),
                            "full_name": row.get("full_name", ""),
                            "username": row.get("username", ""),
                            "is_active": row.get("is_active", ""),
                            "verified_sub_version": row.get("verified_sub_version", ""),
                            "created_at": row.get("created_at", row.get("joined_at", "")),
                        }
                    )

            db_path = sqlite_database_path()
            if db_path is not None and db_path.exists():
                await _sqlite_backup_async(db_path, workdir / "database.db")
            else:
                dump = await dump_all_tables()
                (workdir / "database.json").write_text(
                    json.dumps(dump, ensure_ascii=False, indent=2, default=str),
                    encoding="utf-8",
                )

            stamp = utcnow().strftime("%Y%m%d-%H%M%S")
            zip_path = workdir / f"backup-{stamp}.zip"
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
                for item in workdir.iterdir():
                    if item == zip_path or not item.is_file():
                        continue
                    archive.write(item, arcname=item.name)

            await callback.bot.send_document(
                chat_id=callback.from_user.id,
                document=FSInputFile(zip_path),
                caption=(
                    "💾 <b>Baza zahirasi</b>\n\n"
                    f"👥 Foydalanuvchilar: <b>{len(users)}</b>\n"
                    f"📦 Hajm: <b>{human_size(zip_path.stat().st_size)}</b>"
                ),
            )
    except Exception as exc:
        logger.exception("Backup failed: %s", exc)
        try:
            await callback.bot.send_message(
                callback.from_user.id,
                "❌ Zahira yaratishda xatolik yuz berdi.",
            )
        except Exception as exc2:
            logger.debug("Backup error notify failed: %s", exc2)
    finally:
        await safe_delete(wait_message)


async def _sqlite_backup_async(source: Path, target: Path) -> None:
    def _copy() -> None:
        _sqlite_backup(source, target)

    import asyncio

    await asyncio.to_thread(_copy)


@router.message(StateFilter(None), AutoBroadcastFilter())
async def admin_auto_broadcast(message: Message, bot: Bot) -> None:
    user_ids = await get_user_ids(active_only=True)
    if not user_ids:
        await message.answer("❌ Foydalanuvchilar topilmadi.")
        return
    try:
        result = await copy_message_to_users(
            bot=bot,
            user_ids=user_ids,
            from_chat_id=message.chat.id,
            message_id=message.message_id,
        )
        await message.answer(
            f"✅ Xabar {result['sent']} ta foydalanuvchiga yetkazildi!",
            reply_markup=admin_reply_keyboard(auto_on=True),
        )
    except Exception as exc:
        logger.exception("Auto broadcast failed: %s", exc)
        await message.answer("❌ Avto-rassilka xatosi yuz berdi.")


async def _ai_controls_text() -> str:
    ai_on = str(await get_setting(SETTING_AI_ENABLED, "1") or "1") == "1"
    search_on = str(await get_setting(SETTING_MUSIC_SEARCH_ENABLED, "1") or "1") == "1"
    recognition_on = str(await get_setting(SETTING_RECOGNITION_ENABLED, "1") or "1") == "1"
    return (
        "🤖 <b>AI va qidiruv boshqaruvi</b>\n\n"
        f"AI: <b>{'ON' if ai_on else 'OFF'}</b>\n"
        f"Musiqa qidiruvi: <b>{'ON' if search_on else 'OFF'}</b>\n"
        f"Audio recognition: <b>{'ON' if recognition_on else 'OFF'}</b>\n\n"
        "Tugmalar orqali yoqib/o'chiring. Eski admin panel funksiyalari saqlanadi."
    )


@router.callback_query(F.data == "adm:ai")
async def admin_ai_toggle(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    current = str(await get_setting(SETTING_AI_ENABLED, "1") or "1") == "1"
    await set_setting(SETTING_AI_ENABLED, "0" if current else "1")
    await _edit(callback, await _ai_controls_text(), back_to_admin_keyboard())
    await callback.answer("Saqlandi ✅")


@router.callback_query(F.data == "adm:search_toggle")
async def admin_search_toggle(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    current = str(await get_setting(SETTING_MUSIC_SEARCH_ENABLED, "1") or "1") == "1"
    await set_setting(SETTING_MUSIC_SEARCH_ENABLED, "0" if current else "1")
    await _edit(callback, await _ai_controls_text(), back_to_admin_keyboard())
    await callback.answer("Saqlandi ✅")


@router.callback_query(F.data == "adm:rec_toggle")
async def admin_recognition_toggle(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    current = str(await get_setting(SETTING_RECOGNITION_ENABLED, "1") or "1") == "1"
    await set_setting(SETTING_RECOGNITION_ENABLED, "0" if current else "1")
    await _edit(callback, await _ai_controls_text(), back_to_admin_keyboard())
    await callback.answer("Saqlandi ✅")


@router.callback_query(F.data == "adm:ai_stats")
async def admin_ai_stats(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    stats = await get_ai_stats()
    popular_lines = ["• Hozircha yo‘q"]
    if stats.get("popular_tracks"):
        popular_lines = [
            f"• {esc(item['title'])} — {esc(item['performer'])} ({int(item['count'])})"
            for item in stats["popular_tracks"]
        ]
    text = (
        "📈 <b>AI va qidiruv statistikasi</b>\n\n"
        f"AI so‘rovlar (jami): <b>{stats['ai_usage_total']}</b>\n"
        f"AI so‘rovlar (24s): <b>{stats['ai_usage_24h']}</b>\n"
        f"AI provayder xatolari: <b>{stats['ai_provider_errors']}</b>\n"
        f"Qidiruvlar (jami): <b>{stats['searches_total']}</b>\n"
        f"Bo‘sh qidiruvlar: <b>{stats['failed_searches']}</b>\n\n"
        "Mashhur sevimlilar:\n" + "\n".join(popular_lines)
    )
    await _edit(callback, text, back_to_admin_keyboard())
    await callback.answer()


@router.callback_query(F.data == "adm:clear_cache")
async def admin_clear_cache(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer("🧹 Cache tozalanmoqda...")
    counts = await clear_all_caches()
    text = (
        "🧹 <b>Cache tozalandi</b>\n\n"
        f"Audio cache: <b>{counts.get('audio_cache', 0)}</b>\n"
        f"Media cache: <b>{counts.get('media_cache', 0)}</b>\n"
        "Qidiruv xotira keshi ham tozalandi."
    )
    await _edit(callback, text, back_to_admin_keyboard())


@router.callback_query(F.data == "adm:ai_payments")
async def admin_ai_payments(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    payments = await get_pending_ai_payments(limit=10)
    if not payments:
        await _edit(callback, "💳 <b>AI to‘lovlar</b>\n\nKutilayotgan cheklar yo‘q.", back_to_admin_keyboard())
        await callback.answer()
        return
    lines = ["💳 <b>Kutilayotgan AI to‘lov cheklari</b>", ""]
    rows = []
    for payment in payments:
        lines.append(
            f"• ID <code>{payment.id}</code> — user <code>{payment.user_id}</code> — {int(payment.amount)} so‘m"
        )
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"✅ Tasdiqlash #{payment.id}",
                    callback_data=f"ai:pay:approve:{payment.id}",
                ),
                InlineKeyboardButton(
                    text=f"❌ Rad #{payment.id}",
                    callback_data=f"ai:pay:reject:{payment.id}",
                ),
            ]
        )
    rows.append([InlineKeyboardButton(text="⬅️ Admin panel", callback_data="adm:home")])
    await _edit(callback, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data.startswith("adm:"))
async def admin_unknown(callback: CallbackQuery) -> None:
    await callback.answer("❌ Noma'lum bo'lim.", show_alert=True)

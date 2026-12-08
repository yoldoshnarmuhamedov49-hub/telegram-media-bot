from __future__ import annotations

import asyncio
import csv
import json
import logging
import os
import sqlite3
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from bot.config import load_config
from bot.constants import SETTING_SIGNATURE
from bot.database import (
    add_channel,
    delete_channel,
    delete_setting,
    dump_all_tables,
    get_channels,
    get_setting,
    get_stats,
    get_user_ids,
    get_user_rows,
    set_setting,
    sqlite_database_path,
)
from bot.filters import AdminFilter
from bot.keyboards import (
    admin_panel_keyboard,
    back_to_admin_keyboard,
    broadcast_buttons_prompt_keyboard,
    broadcast_preview_keyboard,
    broadcast_type_keyboard,
    cancel_to_admin_keyboard,
    cookies_keyboard,
    signature_keyboard,
    subscription_manage_keyboard,
    subscription_type_keyboard,
)
from bot.services.broadcast import run_broadcast
from bot.states import BroadcastStates, SettingsStates, SubscriptionStates
from bot.utils import (
    esc,
    human_size,
    parse_button_lines,
    safe_delete,
    utcnow,
)

logger = logging.getLogger(__name__)
router = Router(name="admin")
router.message.filter(AdminFilter())
router.callback_query.filter(AdminFilter())

_config = load_config()

ADMIN_PANEL_TEXT = "рџ›  <b>Admin panel</b>\n\nBo'limni tanlang:"


async def _edit(callback: CallbackQuery, text: str, markup=None) -> None:
    if callback.message is not None:
        try:
            await callback.message.edit_text(text, reply_markup=markup)
            return
        except TelegramBadRequest:
            pass
        except Exception:
            pass
    try:
        await callback.bot.send_message(
            callback.from_user.id,
            text,
            reply_markup=markup,
        )
    except Exception:
        pass


def _buttons_markup(buttons: list[dict] | None) -> InlineKeyboardMarkup | None:
    if not buttons:
        return None
    rows = [
        [InlineKeyboardButton(text=str(item["text"]), url=str(item["url"]))]
        for item in buttons
        if item.get("text") and item.get("url")
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


def _subscriptions_text(channels: list) -> str:
    lines = ["рџ”ђ <b>Majburiy obunalar</b>", ""]
    if not channels:
        lines.append("Hozircha kanal qo'shilmagan.")
    else:
        for index, channel in enumerate(channels, start=1):
            icon = "рџ“ў" if channel.kind == "telegram" else "рџ”—"
            status = "вњ… tekshiriladi" if channel.check_enabled else "tekshiruvsiz"
            lines.append(f"{index}. {icon} <b>{esc(channel.title)}</b> вЂ” {status}")
        lines.append("")
        lines.append("O'chirish uchun kanal tugmasini bosing.")
    return "\n".join(lines)


async def _show_subscription_list(
    *,
    bot: Bot,
    chat_id: int,
    callback: CallbackQuery | None = None,
) -> None:
    channels = await get_channels()
    text = _subscriptions_text(channels)
    markup = subscription_manage_keyboard(channels)
    if callback is not None:
        await _edit(callback, text, markup)
    else:
        await bot.send_message(chat_id, text, reply_markup=markup)


def _cookies_status_text() -> str:
    path = _config.cookies_path
    if not path.exists() or path.stat().st_size == 0:
        return (
            "рџЌЄ <b>cookies.txt</b>\n\n"
            "Holat: вќЊ mavjud emas\n\n"
            "YouTube va Instagram uchun cookies faylini yuklang."
        )
    stat = path.stat()
    modified = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
    return (
        "рџЌЄ <b>cookies.txt</b>\n\n"
        "Holat: вњ… mavjud\n"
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


async def _show_broadcast_preview(bot: Bot, chat_id: int, state: FSMContext) -> bool:
    data = await state.get_data()
    bc_type = data.get("bc_type")
    bc_chat_id = data.get("bc_chat_id")
    bc_message_id = data.get("bc_message_id")
    if not bc_type or not bc_chat_id or not bc_message_id:
        await bot.send_message(chat_id, "вќЊ Reklama xabari topilmadi. Qaytadan boshlang.")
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
            "вќЊ Reklama xabarini nusxalab bo'lmadi. Boshqa xabar yuborib ko'ring.",
        )
        return False
    users = await get_user_ids(active_only=True)
    if bc_type == "forward" and buttons:
        mode_text = "рџ“„ Nusxa (copy) вЂ” tugmalar uchun"
    elif bc_type == "forward":
        mode_text = "рџ”Ѓ Forward"
    else:
        mode_text = "рџ“„ Nusxa (copy)"
    text = (
        "рџ“ў <b>Reklama ko'rinishi</b>\n\n"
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
    await message.answer(ADMIN_PANEL_TEXT, reply_markup=admin_panel_keyboard())


@router.callback_query(F.data == "adm:home")
async def admin_home(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _edit(callback, ADMIN_PANEL_TEXT, admin_panel_keyboard())
    await callback.answer()


@router.callback_query(F.data == "adm:stats")
async def admin_stats(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    stats = await get_stats()
    text = (
        "рџ“Љ <b>Statistika</b>\n\n"
        f"рџ‘Ґ Jami foydalanuvchilar: <b>{stats['total_users']}</b>\n"
        f"рџџў Faol: <b>{stats['active_users']}</b>\n"
        f"рџ”ґ Bloklaganlar: <b>{stats['blocked_users']}</b>\n"
        f"рџ†• Oxirgi 24 soat: <b>{stats['joined_24h']}</b>\n"
        f"рџ“… Oxirgi 7 kun: <b>{stats['joined_7d']}</b>\n"
        f"в¬‡пёЏ Jami yuklamalar: <b>{stats['downloads']}</b>\n"
        f"рџЋµ Keshlangan treklar: <b>{stats['cached_tracks']}</b>"
    )
    await _edit(callback, text, back_to_admin_keyboard())
    await callback.answer()


@router.callback_query(F.data == "adm:bc")
async def admin_broadcast_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    text = (
        "рџ“ў <b>Hammaga xabar yuborish</b>\n\n"
        "Reklama turini tanlang:\n\n"
        "рџ“„ <b>Nusxa</b> вЂ” forwarded yozuvisiz toza reklama.\n"
        "рџ”Ѓ <b>Forward</b> вЂ” prosmotr yig'ish uchun."
    )
    await _edit(callback, text, broadcast_type_keyboard())
    await callback.answer()


@router.callback_query(F.data.in_({"adm:bc:copy", "adm:bc:fwd"}))
async def admin_broadcast_type(callback: CallbackQuery, state: FSMContext) -> None:
    mode = "forward" if callback.data == "adm:bc:fwd" else "copy"
    await state.clear()
    await state.set_state(BroadcastStates.waiting_message)
    await state.update_data(bc_type=mode, bc_buttons=[])
    text = (
        "рџ“ў <b>Reklama xabarini yuboring</b>\n\n"
        "Matn, rasm, video yoki audio yuborishingiz mumkin. "
        "Xabar qabul qilingach, tugmalar so'raladi."
    )
    await _edit(callback, text, cancel_to_admin_keyboard())
    await callback.answer()


@router.message(StateFilter(BroadcastStates.waiting_message))
async def admin_broadcast_receive(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if not data.get("bc_type"):
        await state.clear()
        await message.answer("вќЊ Reklama turi topilmadi. Qaytadan boshlang.")
        return
    await state.update_data(
        bc_chat_id=message.chat.id,
        bc_message_id=message.message_id,
    )
    await state.set_state(BroadcastStates.waiting_buttons)
    text = (
        "рџ”— <b>Inline tugmalar</b>\n\n"
        "Xabar ostiga tugma qo'shish uchun quyidagi formatda yuboring:\n\n"
        "<code>Tugma matni - https://t.me/kanal</code>\n\n"
        "Har bir qator вЂ” alohida tugma. "
        "Tugmasiz davom etish uchun pastdagi tugmani bosing."
    )
    await message.answer(text, reply_markup=broadcast_buttons_prompt_keyboard())


@router.callback_query(F.data == "adm:bc:nobtn")
async def admin_broadcast_no_buttons(callback: CallbackQuery, state: FSMContext) -> None:
    if await state.get_state() != BroadcastStates.waiting_buttons.state:
        await callback.answer("вќЊ Bu qadam eskirgan.", show_alert=True)
        return
    await state.update_data(bc_buttons=[])
    await callback.answer()
    await _edit(callback, "вЏі Ko'rinish tayyorlanmoqda...")
    await _show_broadcast_preview(callback.bot, callback.from_user.id, state)


@router.message(StateFilter(BroadcastStates.waiting_buttons), F.text)
async def admin_broadcast_buttons(message: Message, state: FSMContext) -> None:
    try:
        buttons = parse_button_lines(message.text or "")
    except ValueError as exc:
        await message.answer(f"вќЊ {esc(exc)}")
        return
    await state.update_data(
        bc_buttons=[{"text": text, "url": url} for text, url in buttons]
    )
    await message.answer("вЏі Ko'rinish tayyorlanmoqda...")
    await _show_broadcast_preview(message.bot, message.chat.id, state)


@router.message(StateFilter(BroadcastStates.waiting_buttons))
async def admin_broadcast_buttons_wrong(message: Message) -> None:
    await message.answer(
        "вќЊ Matn yuboring yoki <b>вЏ­ Tugmasiz davom etish</b> tugmasini bosing."
    )


@router.callback_query(F.data == "adm:bc:go")
async def admin_broadcast_go(callback: CallbackQuery, state: FSMContext) -> None:
    if await state.get_state() != BroadcastStates.preview.state:
        await callback.answer("вќЊ Bu qadam eskirgan.", show_alert=True)
        return
    data = await state.get_data()
    bc_type = data.get("bc_type")
    bc_chat_id = data.get("bc_chat_id")
    bc_message_id = data.get("bc_message_id")
    if not bc_type or not bc_chat_id or not bc_message_id:
        await callback.answer("вќЊ Reklama topilmadi.", show_alert=True)
        await state.clear()
        return
    user_ids = await get_user_ids(active_only=True)
    if not user_ids:
        await callback.answer("вќЊ Foydalanuvchilar yo'q.", show_alert=True)
        await state.clear()
        await _edit(callback, "вќЊ Foydalanuvchilar topilmadi.", back_to_admin_keyboard())
        return
    await callback.answer("Yuborish boshlandi...")
    await state.clear()
    markup = _buttons_markup(data.get("bc_buttons") or [])

    async def progress(index: int, total: int, sent: int, blocked: int, failed: int) -> None:
        text = (
            "вЏі <b>Rassilka davom etmoqda...</b>\n\n"
            f"рџ“Ё {index}/{total}\n"
            f"вњ… Yuborildi: {sent}\n"
            f"рџљ« Bloklagan: {blocked}\n"
            f"вќЊ Xatolik: {failed}"
        )
        if callback.message is not None:
            try:
                await callback.message.edit_text(text)
            except Exception:
                pass

    if callback.message is not None:
        try:
            await callback.message.edit_text("вЏі <b>Rassilka boshlandi...</b>")
        except Exception:
            pass

    result = await run_broadcast(
        bot=callback.bot,
        user_ids=user_ids,
        mode=str(bc_type),
        from_chat_id=int(bc_chat_id),
        message_id=int(bc_message_id),
        reply_markup=markup,
        progress=progress,
    )
    await state.clear()
    final_text = (
        "вњ… <b>Rassilka yakunlandi</b>\n\n"
        f"рџ‘Ґ Jami: <b>{result['total']}</b>\n"
        f"вњ… Yuborildi: <b>{result['sent']}</b>\n"
        f"рџљ« Bloklagan: <b>{result['blocked']}</b>\n"
        f"вќЊ Xatolik: <b>{result['failed']}</b>"
    )
    if callback.message is not None:
        try:
            await callback.message.edit_text(final_text, reply_markup=back_to_admin_keyboard())
            return
        except Exception:
            pass
    await callback.bot.send_message(
        callback.from_user.id,
        final_text,
        reply_markup=back_to_admin_keyboard(),
    )


@router.callback_query(F.data == "adm:bc:cancel")
async def admin_broadcast_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _edit(callback, "вќЊ Rassilka bekor qilindi.", back_to_admin_keyboard())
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
        "рџ”ђ <b>Kanal qo'shish</b>\n\n"
        "рџ“ў <b>Telegram kanal</b> вЂ” a'zolik tekshiriladi.\n"
        "рџ”— <b>Havolali homiy tugma</b> вЂ” Instagram yoki tashqi havola, "
        "tekshiruvsiz."
    )
    await _edit(callback, text, subscription_type_keyboard())
    await callback.answer()


@router.callback_query(F.data == "adm:sub:add:tg")
async def admin_subscription_add_telegram(callback: CallbackQuery, state: FSMContext) -> None:
    channels = await get_channels()
    if len(channels) >= 15:
        await callback.answer("вќЊ Ko'pi bilan 15 ta kanal qo'shish mumkin.", show_alert=True)
        return
    await state.clear()
    await state.set_state(SubscriptionStates.waiting_chat)
    text = (
        "рџ“ў <b>Telegram kanal qo'shish</b>\n\n"
        "Kanal username (@kanal) yoki <code>-100...</code> ID sini yuboring.\n\n"
        "вљ пёЏ Bot kanalda admin bo'lishi shart."
    )
    await _edit(callback, text, cancel_to_admin_keyboard())
    await callback.answer()


@router.callback_query(F.data == "adm:sub:add:link")
async def admin_subscription_add_link(callback: CallbackQuery, state: FSMContext) -> None:
    channels = await get_channels()
    if len(channels) >= 15:
        await callback.answer("вќЊ Ko'pi bilan 15 ta kanal qo'shish mumkin.", show_alert=True)
        return
    await state.clear()
    await state.set_state(SubscriptionStates.waiting_link_button)
    text = (
        "рџ”— <b>Havolali homiy tugma</b>\n\n"
        "Quyidagi formatda yuboring:\n\n"
        "<code>Tugma matni - https://instagram.com/...</code>\n\n"
        "Bu tugma obuna ro'yxatida ko'rinadi, lekin a'zolik tekshirilmaydi."
    )
    await _edit(callback, text, cancel_to_admin_keyboard())
    await callback.answer()


@router.message(StateFilter(SubscriptionStates.waiting_chat), F.text)
async def admin_subscription_chat(message: Message, state: FSMContext, bot: Bot) -> None:
    reference = _normalize_chat_reference(message.text or "")
    if not reference:
        await message.answer(
            "вќЊ Noto'g'ri format. @username yoki <code>-100...</code> ID yuboring."
        )
        return
    try:
        chat = await bot.get_chat(reference)
    except Exception as exc:
        await message.answer(f"вќЊ Kanal topilmadi: <code>{esc(str(exc)[:200])}</code>")
        return
    if chat.type not in ("channel", "supergroup"):
        await message.answer("вќЊ Bu kanal yoki supergroup emas.")
        return
    channels = await get_channels()
    if any(channel.chat_id == str(chat.id) for channel in channels):
        await message.answer("вќЊ Bu kanal allaqachon qo'shilgan.")
        return
    try:
        member = await bot.get_chat_member(chat.id, bot.id)
    except Exception as exc:
        await message.answer(
            f"вќЊ Botning kanaldagi holatini tekshirib bo'lmadi: "
            f"<code>{esc(str(exc)[:200])}</code>"
        )
        return
    if member.status not in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR):
        await message.answer(
            "вќЊ Bot bu kanalda admin emas. Avval botni kanalga admin qilib qo'shing."
        )
        return
    await state.update_data(
        pending_chat_id=str(chat.id),
        pending_title=chat.title or chat.username or str(chat.id),
        pending_username=chat.username or "",
    )
    await state.set_state(SubscriptionStates.waiting_link)
    text = (
        "рџ”— <b>Ulanish havolasi</b>\n\n"
        "Kanalga olib boruvchi havolani yuboring.\n"
        "Avtomatik yaratish uchun <code>-</code> yuboring."
    )
    await message.answer(text, reply_markup=cancel_to_admin_keyboard())


@router.message(StateFilter(SubscriptionStates.waiting_chat))
async def admin_subscription_chat_wrong(message: Message) -> None:
    await message.answer("вќЊ Matn yuboring: @username yoki -100... ID.")


@router.message(StateFilter(SubscriptionStates.waiting_link), F.text)
async def admin_subscription_link(message: Message, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    chat_id = str(data.get("pending_chat_id") or "")
    title = str(data.get("pending_title") or "")
    username = str(data.get("pending_username") or "")
    if not chat_id or not title:
        await state.clear()
        await message.answer("вќЊ Ma'lumotlar topilmadi. Qaytadan boshlang.")
        return
    raw = (message.text or "").strip()
    invite_link = ""
    if raw == "-":
        if username:
            invite_link = f"https://t.me/{username}"
        else:
            try:
                invite_link = await bot.export_chat_invite_link(int(chat_id))
            except Exception as exc:
                await message.answer(
                    f"вќЊ Avtomatik havola yaratib bo'lmadi: "
                    f"<code>{esc(str(exc)[:200])}</code>\n\n"
                    "Kanal havolasini qo'lda yuboring."
                )
                return
    else:
        if not raw.startswith(("http://", "https://")):
            await message.answer("вќЊ Havola http:// yoki https:// bilan boshlanishi kerak.")
            return
        invite_link = raw
    await add_channel(
        kind="telegram",
        title=title,
        chat_id=chat_id,
        username=username or None,
        invite_link=invite_link,
        check_enabled=True,
    )
    await state.clear()
    channels = await get_channels()
    await message.answer(
        f"вњ… <b>{esc(title)}</b> kanali qo'shildi.\n\n{_subscriptions_text(channels)}",
        reply_markup=subscription_manage_keyboard(channels),
    )


@router.message(StateFilter(SubscriptionStates.waiting_link))
async def admin_subscription_link_wrong(message: Message) -> None:
    await message.answer("вќЊ Havola yuboring yoki avtomatik uchun <code>-</code> yuboring.")


@router.message(StateFilter(SubscriptionStates.waiting_link_button), F.text)
async def admin_subscription_link_button(message: Message, state: FSMContext) -> None:
    try:
        buttons = parse_button_lines(message.text or "")
    except ValueError as exc:
        await message.answer(f"вќЊ {esc(exc)}")
        return
    if len(buttons) != 1:
        await message.answer("вќЊ Faqat bitta tugma kiriting.")
        return
    title, url = buttons[0]
    channels = await get_channels()
    if any(channel.invite_link == url for channel in channels):
        await message.answer("вќЊ Bu havola allaqachon qo'shilgan.")
        return
    await add_channel(
        kind="link",
        title=title,
        invite_link=url,
        check_enabled=False,
    )
    await state.clear()
    channels = await get_channels()
    await message.answer(
        f"вњ… <b>{esc(title)}</b> homiy tugmasi qo'shildi.\n\n{_subscriptions_text(channels)}",
        reply_markup=subscription_manage_keyboard(channels),
    )


@router.message(StateFilter(SubscriptionStates.waiting_link_button))
async def admin_subscription_link_button_wrong(message: Message) -> None:
    await message.answer(
        "вќЊ Matn yuboring. Format: <code>Tugma matni - https://...</code>"
    )


@router.callback_query(F.data.startswith("adm:sub:del:"))
async def admin_subscription_delete(callback: CallbackQuery, state: FSMContext) -> None:
    raw_id = (callback.data or "").rsplit(":", 1)[-1]
    try:
        channel_id = int(raw_id)
    except ValueError:
        await callback.answer("вќЊ Noto'g'ri kanal.", show_alert=True)
        return
    deleted = await delete_channel(channel_id)
    if not deleted:
        await callback.answer("вќЊ Kanal topilmadi.", show_alert=True)
        return
    await state.clear()
    await _show_subscription_list(
        bot=callback.bot,
        chat_id=callback.from_user.id,
        callback=callback,
    )
    await callback.answer("вњ… O'chirildi")


@router.callback_query(F.data == "adm:sign")
async def admin_signature(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    signature = await get_setting(SETTING_SIGNATURE)
    shown = esc(signature) if signature else "o'rnatilmagan"
    text = (
        "рџ“Њ <b>Reklama imzosi</b>\n\n"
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
        "вњЏпёЏ <b>Yangi imzo</b>\n\nImzo matnini yuboring (500 belgigacha).",
        cancel_to_admin_keyboard(),
    )
    await callback.answer()


@router.message(StateFilter(SettingsStates.waiting_signature), F.text)
async def admin_signature_receive(message: Message, state: FSMContext) -> None:
    signature = (message.text or "").strip()
    if not signature:
        await message.answer("вќЊ Imzo bo'sh bo'lmasligi kerak.")
        return
    if len(signature) > 500:
        await message.answer("вќЊ Imzo 500 belgidan oshmasligi kerak.")
        return
    await set_setting(SETTING_SIGNATURE, signature)
    await state.clear()
    await message.answer(
        "вњ… Reklama imzosi saqlandi.",
        reply_markup=back_to_admin_keyboard(),
    )


@router.message(StateFilter(SettingsStates.waiting_signature))
async def admin_signature_wrong(message: Message) -> None:
    await message.answer("вќЊ Imzo matnini yuboring.")


@router.callback_query(F.data == "adm:sign:clear")
async def admin_signature_clear(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await delete_setting(SETTING_SIGNATURE)
    await _edit(callback, "рџ—‘ Reklama imzosi o'chirildi.", back_to_admin_keyboard())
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
        "рџЌЄ <b>cookies.txt yangilash</b>\n\n"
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
        await message.answer("вќЊ Faqat .txt fayl yuboring.")
        return
    if (document.file_size or 0) > 5 * 1024 * 1024:
        await message.answer("вќЊ Fayl hajmi 5 MB dan oshmasligi kerak.")
        return
    try:
        with tempfile.TemporaryDirectory(prefix="melody-cookies-") as directory:
            temp_path = Path(directory) / "cookies.txt"
            await bot.download(document, destination=temp_path)
            if not temp_path.exists() or temp_path.stat().st_size == 0:
                await message.answer("вќЊ Fayl bo'sh.")
                return
            data = temp_path.read_bytes()
            if b"\x00" in data:
                await message.answer("вќЊ Fayl matn formatida emas.")
                return
            staging = _config.project_root / "cookies.txt.new"
            staging.write_bytes(data)
            os.replace(staging, _config.cookies_path)
    except Exception as exc:
        logger.exception("Cookies update failed: %s", exc)
        await message.answer("вќЊ cookies.txt faylini saqlashda xatolik yuz berdi.")
        return
    await state.clear()
    await message.answer(
        "вњ… cookies.txt yangilandi.\n\n" + _cookies_status_text(),
        reply_markup=back_to_admin_keyboard(),
    )


@router.message(StateFilter(SettingsStates.waiting_cookies))
async def admin_cookies_wrong(message: Message) -> None:
    await message.answer("вќЊ cookies.txt faylini <code>.txt</code> hujjat sifatida yuboring.")


@router.callback_query(F.data == "adm:backup")
async def admin_backup(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer("Zahira tayyorlanmoqda...")
    wait_message = None
    if callback.message is not None:
        wait_message = await callback.message.answer("вЏі")
    try:
        with tempfile.TemporaryDirectory(prefix="melody-backup-") as directory:
            workdir = Path(directory)
            users = await get_user_rows()
            csv_path = workdir / "users.csv"
            fieldnames = [
                "id",
                "username",
                "first_name",
                "last_name",
                "is_active",
                "joined_at",
                "last_seen_at",
            ]
            with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
                writer = csv.DictWriter(handle, fieldnames=fieldnames)
                writer.writeheader()
                for row in users:
                    writer.writerow(row)

            db_path = sqlite_database_path()
            if db_path is not None and db_path.exists():
                await asyncio.to_thread(_sqlite_backup, db_path, workdir / "database.db")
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
                    "рџ’ѕ <b>Baza zahirasi</b>\n\n"
                    f"рџ‘Ґ Foydalanuvchilar: <b>{len(users)}</b>\n"
                    f"рџ“¦ Hajm: <b>{human_size(zip_path.stat().st_size)}</b>"
                ),
            )
    except Exception as exc:
        logger.exception("Backup failed: %s", exc)
        try:
            await callback.bot.send_message(
                callback.from_user.id,
                "вќЊ Zahira yaratishda xatolik yuz berdi.",
            )
        except Exception:
            pass
    finally:
        await safe_delete(wait_message)


@router.callback_query(F.data.startswith("adm:"))
async def admin_unknown(callback: CallbackQuery) -> None:
    await callback.answer("вќЊ Noma'lum bo'lim.", show_alert=True)

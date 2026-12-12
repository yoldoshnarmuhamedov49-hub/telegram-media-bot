from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    ChatMemberUpdated,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from aiogram.types import (
    ChatJoinRequest as TelegramChatJoinRequest,
)

from bot.config import load_config
from bot.database import (
    add_join_request,
    delete_join_request,
    get_channels,
    get_int_setting,
    get_setting,
    upsert_known_chat,
)
from bot.keyboards import admin_reply_keyboard, user_main_reply_keyboard
from bot.services.subscriptions import (
    missing_subscription_keyboard,
    missing_subscription_text,
    verify_subscription,
)
from bot.utils import esc, safe_delete, safe_edit_text

logger = logging.getLogger(__name__)
router = Router(name="start")
_config = load_config()


def _start_text(name: str) -> str:
    return (
        f"👋 Assalomu alaykum, <b>{esc(name)}</b>!\n\n"
        "🎵 <b>Melody Music Station</b> — musiqa qidirish, media yuklash va Shazam boti.\n\n"
        "Menga:\n"
        "• qo'shiq nomi yoki ijrochi yuboring — ro'yxatdan tanlang;\n"
        "• YouTube, Instagram, TikTok, Pinterest yoki Telegram Stories havolasini "
        "yuboring — yuklab beraman;\n"
        "• video, ovozli xabar yoki dumaloq video yuboring — qo'shiqni topaman.\n\n"
        "Boshlash uchun qo'shiq nomini yozing 👇"
    )


async def _invite_link(bot: Bot, chat) -> str | None:
    username = getattr(chat, "username", None)
    if username:
        return f"https://t.me/{username}"
    try:
        return await bot.create_chat_invite_link(chat.id)
    except Exception as exc:
        logger.debug("Invite link creation failed for %s: %s", chat.id, exc)
        return None


async def _save_known_chat(bot: Bot, chat):
    invite_link = await _invite_link(bot, chat)
    title = getattr(chat, "title", None) or getattr(chat, "username", None) or str(chat.id)
    return await upsert_known_chat(
        chat_id=str(chat.id),
        title=str(title),
        username=getattr(chat, "username", None),
        chat_type=str(getattr(chat, "type", "channel")),
        invite_link=invite_link,
    )


async def _notify_admin_known(bot: Bot, known) -> None:
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="➕ Majburiy obunaga qo'shish",
                    callback_data=f"adm:known:add:{known.chat_id}",
                )
            ]
        ]
    )
    text = (
        f"🔔 Bot yangi joyga admin qilindi: <b>{esc(known.title or known.chat_id)}</b>\n\n"
        f"Turi: <code>{esc(known.chat_type)}</code>\n"
        f"Chat ID: <code>{esc(known.chat_id)}</code>"
    )
    try:
        await bot.send_message(_config.admin_id, text, reply_markup=markup)
    except Exception as exc:
        logger.debug("Admin known-chat notice failed: %s", exc)


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    name = message.from_user.first_name if message.from_user else "do'stim"
    markup = user_main_reply_keyboard(include_admin=False)
    if message.from_user and message.from_user.id == _config.admin_id:
        auto_raw = await get_setting("auto_broadcast_mode", "0")
        markup = admin_reply_keyboard(auto_on=str(auto_raw or "0") == "1")
    await message.answer(_start_text(name), reply_markup=markup)


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(
        "ℹ️ <b>Yordam</b>\n\n"
        "🎵 <b>Musiqa qidirish:</b> qo'shiq nomi yoki ijrochi nomini yozing.\n"
        "📥 <b>Media yuklash:</b> YouTube, Instagram, TikTok, Pinterest yoki "
        "Telegram Stories havolasini yuboring.\n"
        "🎤 <b>Shazam:</b> video, ovozli xabar, audio yoki dumaloq video yuboring.\n\n"
        "Savollar bo'lsa, administratorga murojaat qiling."
    )


@router.message(Command("connect"))
async def cmd_connect(message: Message, bot: Bot) -> None:
    if message.from_user is None or message.from_user.id != _config.admin_id:
        await message.answer("⛔️ Bu buyruq faqat administrator uchun.")
        return
    if message.chat.type == "private":
        await message.answer("ℹ️ /connect buyrug'ini bot admin bo'lgan guruh yoki kanalda yozing.")
        return
    known = await _save_known_chat(bot, message.chat)
    await _notify_admin_known(bot, known)
    await message.answer(
        f"✅ <b>{esc(known.title or known.chat_id)}</b> saqlandi.\n"
        "Admin paneldan «Majburiy obuna» orqali qo'shishingiz mumkin."
    )


@router.callback_query(F.data == "check_sub")
async def check_subscription(callback: CallbackQuery, bot: Bot) -> None:
    channels = await get_channels()
    missing = await verify_subscription(bot, callback.from_user.id, channels)
    if missing:
        missing_titles = ", ".join(channel.title for channel in missing[:3])
        alert_text = "❌ Siz hali barcha guruh va kanallarga obuna bo'lmagansiz!"
        if missing_titles:
            alert_text += f"\nQolgan: {missing_titles}"
        await callback.answer(
            alert_text,
            show_alert=True,
        )
        if callback.message is not None:
            await safe_edit_text(
                callback.message,
                missing_subscription_text(missing),
                reply_markup=missing_subscription_keyboard(missing),
            )
        return
    await callback.answer("✅ Obuna tasdiqlandi!")
    old_message = callback.message
    chat_id = callback.message.chat.id if callback.message is not None else callback.from_user.id
    await safe_delete(old_message)
    await bot.send_message(
        chat_id,
        "✅ <b>Obunangiz tasdiqlandi!</b>\n\n"
        "🎵 Endi qo'shiq nomini, Instagram / TikTok / YouTube / Pinterest linkini "
        "yoki video va ovozli xabar yuborishingiz mumkin!",
    )


@router.my_chat_member()
async def my_chat_member_changed(event: ChatMemberUpdated, bot: Bot) -> None:
    new_status = event.new_chat_member.status
    if new_status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR):
        try:
            known = await _save_known_chat(bot, event.chat)
            await _notify_admin_known(bot, known)
        except Exception as exc:
            logger.warning("Known chat save failed for %s: %s", event.chat.id, exc)
    elif new_status in (ChatMemberStatus.LEFT, ChatMemberStatus.KICKED):
        logger.info("Bot removed from chat %s", event.chat.id)


@router.chat_member()
async def chat_member_changed(event: ChatMemberUpdated) -> None:
    user = event.new_chat_member.user
    status = event.new_chat_member.status
    if status in (ChatMemberStatus.LEFT, ChatMemberStatus.KICKED):
        await delete_join_request(str(event.chat.id), int(user.id))


@router.chat_join_request()
async def chat_join_request_received(event: TelegramChatJoinRequest) -> None:
    await add_join_request(str(event.chat.id), int(event.from_user.id))


@router.message(Command("check_sub"))
async def check_sub_command_fallback(message: Message) -> None:
    raw = await get_int_setting("sub_version", 0)
    _ = raw
    await message.answer("✅ Obunani tekshirish tugmasini bosing.")

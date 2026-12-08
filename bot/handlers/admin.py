import asyncio
import io
import os

from aiogram import F, Router
from aiogram.exceptions import TelegramForbiddenError
from aiogram.fsm.context import FSMContext
from aiogram.filters import Command, StateFilter
from aiogram.types import CallbackQuery, Document, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select

from bot import config, database as db, keyboards as kb
from bot.client import bot
from bot.states import AdminStates

router = Router()

ADMIN_PANEL_TEXT = "\U0001F510 Admin paneli"

AD_CONFIRM_TEXT = "\U0001F4E2 Reklama qabul qilindi. Tasdiqlangiz yoki bekor qiling."


async def cmd_stats(query: CallbackQuery) -> None:
    stats = await db.get_stats()
    text = (
        "\U0001F4CA Statistika\n\n"
        "Jami foydalanuvchilar: %d\n"
        "Faol: %d\n"
        "Bloklangan: %d\n\n"
        "Yuklamalar: %d\n"
        "Keshlangan treklar: %d"
        % (
            stats.get("total_users") or 0,
            stats.get("active_users") or 0,
            stats.get("blocked_users") or 0,
            stats.get("downloads") or 0,
            stats.get("cached_tracks") or 0,
        )
    )
    await query.message.edit_text(text)


async def run_broadcast(ad_chat_id: int, ad_message_id: int, mode: str) -> str:
    async with db.AsyncSessionLocal() as session:
        users = list(
            (
                await session.execute(select(db.User).where(db.User.is_active == True))
            ).scalars().all()
        )
    sent = 0
    blocked = 0
    for u in users:
        try:
            if mode == "copy":
                await bot.copy_message(chat_id=u.telegram_id, from_chat_id=ad_chat_id, message_id=ad_message_id)
            else:
                await bot.forward_message(chat_id=u.telegram_id, from_chat_id=ad_chat_id, message_id=ad_message_id)
            sent = sent + 1
        except TelegramForbiddenError:
            u.is_active = False
            await u.save(update_fields=["is_active"])
            blocked = blocked + 1
        except Exception:
            blocked = blocked + 1
        await asyncio.sleep(0.04)
    return "Yubildi: %d, bloklandi: %d" % (sent, blocked)


async def do_broadcast(query: CallbackQuery, state: FSMContext) -> None:
    st_data = await state.get_data() or {}
    mode = st_data.get("mode") or "copy"
    ad_chat_id = st_data.get("chat_id")
    ad_message_id = st_data.get("message_id")
    if ad_chat_id is None or ad_message_id is None:
        await query.message.edit_text("\u274c Reklama ma'lumotini topilmadi.")
        await state.clear()
        return
    report = await run_broadcast(ad_chat_id, ad_message_id, mode)
    await state.clear()
    await query.message.edit_text("\U0001F4E2 Yuborish tugallandi.\n\n" + report)


@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext) -> None:
    if message.from_user.id != config.ADMIN_ID:
        return
    await state.clear()
    await message.answer(ADMIN_PANEL_TEXT, reply_markup=kb.admin_keyboard())


@router.callback_query(F.data.startswith("adm:"))
async def admin_callback_handler(query: CallbackQuery, state: FSMContext) -> None:
    data = query.data or ""
    await query.answer()
    if query.from_user.id != config.ADMIN_ID:
        return
    if data == "adm:stats":
        await cmd_stats(query)
    elif data == "adm:ad":
        await state.set_state(AdminStates.AD)
        await state.update_data({"mode": "copy"})
        await query.message.edit_text("\U0001F4E2 Reklama joylashda. Reklama matni yoki xabarini yuboring.")
    elif data == "adm:ad:copy":
        await state.set_state(AdminStates.AD)
        await state.update_data({"mode": "copy"})
        await query.message.edit_text("\U0001F4E2 Reklama nusxadan yuborish rejimida. Reklama matni yoki xabarini yuboring.")
    elif data == "adm:ad:forward":
        await state.set_state(AdminStates.AD)
        await state.update_data({"mode": "forward"})
        await query.message.edit_text("\U0001F4E2 Reklama forward qilish rejimida. Reklama xabarini forward qiling.")
    elif data == "adm:ad:ok":
        if state.get_state() is AdminStates.AD_CONFIRM:
            await do_broadcast(query, state)
        else:
            await state.clear()
    elif data == "adm:ad:cancel":
        await state.clear()
        await query.message.edit_text("\u274c Bekor qilindi.")
    elif data == "adm:ch":
        await query.message.edit_text(
            "\U0001F510 Majburiy kanallar boshqaruvi",
            reply_markup=kb.admin_channels_keyboard(),
        )
    elif data == "adm:chlist":
        async with db.AsyncSessionLocal() as session:
            channels = await db.get_all_channels(session)
        lines = ["\U0001F510 Majburiy kanallar:"]
        for c in channels:
            lines.append("- %s (id=%s, type=%s, active=%s)" % (c.title, c.chat_id, c.type, c.is_active))
        await query.message.edit_text("\n".join(lines))
    elif data == "adm:chadd":
        await state.set_state(AdminStates.CHAN)
        await state.update_data({"kind": "telegram"})
        await query.message.edit_text("Kanal username yoki -100 ID ni yuboring.")
    elif data == "adm:chaddv":
        await state.set_state(AdminStates.CHAN)
        await state.update_data({"kind": "voice"})
        await query.message.edit_text("Homiy tugma (ro'yxatdan o'tkazilgan) kanali havolasi yuboring.")
    elif data == "adm:cap":
        current = ""
        async with db.AsyncSessionLocal() as session:
            current = await db.get_setting(session, "ad_caption")
        await query.message.edit_text(
            "\U0001F4CC Reklama imzosi holati:\n\n" + (current if current else "Imzo hozirda o'rnatilmagan.")
        )
    elif data == "adm:capset":
        await state.set_state(AdminStates.CAPTION)
        await query.message.edit_text("\U0001F4CC Reklama imzosi matnini yuboring.")
    elif data == "adm:capdel":
        async with db.AsyncSessionLocal() as session:
            await db.set_setting(session, "ad_caption", "")
        await query.message.edit_text("\U0001F4CC Reklama imzosi o'chirildi.")
    elif data == "adm:ck":
        await state.set_state(AdminStates.COOKIES)
        await query.message.edit_text("\U0001F36E Cookies.txt faylini yuboring.")
    elif data == "adm:bk":
        await query.message.answer("\U0001F4BE Baza backup boshlandi.")
        async with db.AsyncSessionLocal() as session:
            users = list((await session.execute(select(db.User))).scalars().all())
        lines = ["Foydalanuvchilar:"]
        for u in users:
            lines.append("- tg_id=%s, username=%s, active=%s" % (u.telegram_id, u.username, u.is_active))
        await bot.send_message(chat_id=config.ADMIN_ID, text="\n".join(lines))
        db_path = os.path.abspath("./data/bot.db")
        if os.path.exists(db_path):
            with open(db_path, "rb") as f:
                await bot.send_document(chat_id=config.ADMIN_ID, document=io.BytesIO(f.read()), filename="bot.db")


@router.message(StateFilter(AdminStates.AD))
async def admin_ad_message_handler(message: Message, state: FSMContext) -> None:
    if message.from_user.id != config.ADMIN_ID:
        return
    ad = message
    mode = (await state.get_data()).get("mode") or "copy"
    src_chat_id = ad.chat.id
    src_message_id = ad.message_id
    if mode == "forward":
        origin = ad.forward_origin
        if origin is not None and hasattr(origin, "chat") and origin.chat is not None:
            src_chat_id = origin.chat.id
            src_message_id = origin.message_id
    await state.set_state(AdminStates.AD_CONFIRM)
    await state.update_data({"mode": mode, "chat_id": src_chat_id, "message_id": src_message_id})
    confirm_kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton("\u2705 Tasdiqlash", callback_data="adm:ad:ok"),
                InlineKeyboardButton("\u274c Bekor qilish", callback_data="adm:ad:cancel"),
            ]
        ]
    )
    await message.answer("\U0001F4E2 Reklama qabul qilindi. Tasdiqlangiz yoki bekor qiling.", reply_markup=confirm_kb)


@router.message(StateFilter(AdminStates.CHAN))
async def admin_chan_message_handler(message: Message, state: FSMContext) -> None:
    if message.from_user.id != config.ADMIN_ID:
        return
    data = await state.get_data() or {}
    kind = data.get("kind")
    if kind == "telegram":
        text = (message.text or "").strip()
        if not text:
            return
        chat_id = int(text) if text.startswith("-") else None
        resolved = None
        if chat_id is None:
            try:
                resolved = await bot.get_chat(chat_id=text.lstrip("@"))
            except Exception:
                resolved = None
            if resolved is not None and resolved.id is not None:
                chat_id = resolved.id
        if chat_id is None:
            await message.answer("\u274c Noto'g'ri kanal.")
            return
        try:
            me = await bot.get_me()
            member = await bot.get_chat_member(chat_id=chat_id, user_id=me.id)
            status = getattr(member, "status", None)
        except Exception:
            status = None
        if status not in ("creator", "administrator"):
            await message.answer("\u274c Bot bu kanalda admin emas.")
            return
        async with db.AsyncSessionLocal() as session:
            existing = (
                await session.execute(select(db.Channel).where(db.Channel.chat_id == chat_id))
            ).scalar_one_or_none()
            if existing is None:
                await db.add_channel(session, chat_id, str(chat_id), None, None, "telegram")
        await message.answer("\u2705 Kanal qo'shildi.")
    await state.clear()


@router.message(StateFilter(AdminStates.COOKIES))
async def admin_cookies_message_handler(message: Message, state: FSMContext) -> None:
    if message.from_user.id != config.ADMIN_ID:
        return
    document = message.document
    if document is None:
        await message.answer("\u274c Cookies.txt faylini yuboring.")
        return
    tmp_dir = os.path.join("downloads", "cookies")
    os.makedirs(tmp_dir, exist_ok=True)
    cookies_path = os.path.join(tmp_dir, "cookies.txt")
    await bot.download_file(document.file_id, cookies_path)
    await message.answer("\u2705 Cookies.txt yangiladi.")


@router.message(StateFilter(AdminStates.CAPTION))
async def admin_caption_message_handler(message: Message, state: FSMContext) -> None:
    if message.from_user.id != config.ADMIN_ID:
        return
    text = (message.text or "").strip()
    async with db.AsyncSessionLocal() as session:
        await db.set_setting(session, "ad_caption", text)
    await state.clear()
    await message.answer("\u2705 Reklama imzosi saqlandi.")


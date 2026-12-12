from __future__ import annotations

import html
from typing import Any

from aiogram import Bot

from bot.constants import SEARCH_PAGE_SIZE
from bot.keyboards import music_page_keyboard
from bot.services.sessions import create_music_session
from bot.utils import esc, format_duration


def _display_title(result: dict[str, Any]) -> str:
    title = str(result.get("title") or "Noma'lum")
    performer = str(result.get("performer") or result.get("artist") or "").strip()
    if performer and performer.lower() not in title.lower():
        return f"{title} - {performer}"
    return title


def render_music_page(
    query: str,
    results: list[dict[str, Any]],
    page: int,
    recognized: dict[str, Any] | None = None,
) -> str:
    lines: list[str] = []
    if recognized:
        title = str(recognized.get("title") or "")
        artist = str(recognized.get("artist") or "")
        if artist and title:
            lines.append(f"🎵 <b>Topildi:</b> {esc(artist)} - {esc(title)}")
        elif title:
            lines.append(f"🎵 <b>Topildi:</b> {esc(title)}")
        lines.append("")
    lines.append(f"🔍 {esc(query)}")
    lines.append("")
    if page == 0 and not recognized and results:
        top = results[0]
        top_title = esc(top.get("title") or "Noma'lum")
        top_url = str(top.get("url") or top.get("webpage_url") or "")
        if top_url.startswith(("http://", "https://")):
            top_title = f'<a href="{html.escape(top_url, quote=True)}">{top_title}</a>'
        lines.append("🎵 <b>MUSIQA TOPILDI</b>")
        lines.append(f"🎧 Nomi: {top_title}")
        top_performer = str(top.get("performer") or top.get("artist") or "")
        if top_performer:
            lines.append(f"👤 Artist: {esc(top_performer)}")
        lines.append(f"⏱ Davomiyligi: {format_duration(top.get('duration'))}")
        top_album = str(top.get("album") or "")
        if top_album:
            lines.append(f"💿 Albom: {esc(top_album)}")
        top_source = str(top.get("source") or "")
        if top_source:
            lines.append(f"🌐 Manba: {esc(top_source)}")
        lines.append("")
    start = page * SEARCH_PAGE_SIZE
    page_results = results[start : start + SEARCH_PAGE_SIZE]
    for offset, result in enumerate(page_results, start=1):
        duration = format_duration(result.get("duration"))
        lines.append(f"<b>{offset}.</b> {esc(_display_title(result))} <b>{duration}</b>")
    return "\n".join(lines)


async def send_music_results(
    *,
    bot: Bot,
    chat_id: int,
    user_id: int,
    query: str,
    results: list[dict[str, Any]],
    source: str = "search",
    recognized: dict[str, Any] | None = None,
) -> str:
    session_id = await create_music_session(
        user_id=user_id,
        query=query,
        results=results,
        source=source,
        recognized=recognized,
    )
    text = render_music_page(query, results, 0, recognized)
    await bot.send_message(
        chat_id,
        text,
        reply_markup=music_page_keyboard(session_id, 0, len(results)),
    )
    return session_id

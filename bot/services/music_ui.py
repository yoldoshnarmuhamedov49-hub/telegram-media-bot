from __future__ import annotations

from typing import Any

from aiogram import Bot

from bot.constants import SEARCH_PAGE_SIZE
from bot.keyboards import music_page_keyboard
from bot.services.sessions import create_music_session
from bot.utils import esc, format_duration


def render_music_page(
    query: str,
    results: list[dict[str, Any]],
    page: int,
    recognized: dict[str, Any] | None = None,
) -> str:
    lines: list[str] = []
    if recognized:
        title = recognized.get("title") or ""
        artist = recognized.get("artist") or ""
        header = f"🎵 <b>Topildi:</b> {esc(title)}"
        if artist:
            header += f" — {esc(artist)}"
        lines.append(header)
        lines.append("")
    lines.append(f"🔍 {esc(query)}")
    lines.append("")
    start = page * SEARCH_PAGE_SIZE
    for offset, result in enumerate(results[start : start + SEARCH_PAGE_SIZE], start=1):
        title = esc(result.get("title") or "Noma'lum")
        duration = format_duration(result.get("duration"))
        lines.append(f"<b>{offset}.</b> {title} <b>{duration}</b>")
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
) -> None:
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

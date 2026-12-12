from __future__ import annotations

from typing import Any

from bot.database import create_playlist, get_playlist_tracks
from bot.services.ai_engine import AIIntent, understand_query
from bot.services.music_search import search_for_playlist
from bot.utils import esc, format_duration


def default_playlist_title(intent: AIIntent) -> str:
    bits = [bit for bit in (intent.mood, intent.genre, intent.language_filter, intent.artist) if bit]
    if bits:
        return " ".join(bits).title() + " Playlist"
    return "AI Playlist"


async def create_ai_playlist(
    text: str,
    *,
    user_id: int,
    intent: AIIntent | None = None,
) -> tuple[Any, list[Any], AIIntent]:
    parsed = intent or await understand_query(text, user_id=user_id)
    if parsed.intent != "playlist":
        parsed.intent = "playlist"
    results = await search_for_playlist(parsed, user_id=user_id)
    title = default_playlist_title(parsed)
    playlist = await create_playlist(
        user_id=user_id,
        title=title,
        mood=parsed.mood,
        language=parsed.language_filter or parsed.language,
        results=results,
    )
    tracks = await get_playlist_tracks(int(playlist.id))
    return playlist, tracks, parsed


def format_playlist_text(playlist: Any, tracks: list[Any]) -> str:
    lines = [f"📀 <b>{esc(playlist.title)}</b>", ""]
    if not tracks:
        lines.append("Playlist bo‘sh.")
        return "\n".join(lines)
    for track in tracks:
        performer = str(getattr(track, "performer", "") or "")
        label = str(getattr(track, "title", "") or "Audio")
        if performer and performer.lower() not in label.lower():
            label = f"{label} - {performer}"
        lines.append(f"<b>{int(track.position)}.</b> {esc(label)} <b>{format_duration(track.duration)}</b>")
    return "\n".join(lines)

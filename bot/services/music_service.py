import html

from aiogram import Bot
from aiogram.fsm.context import FSMContext

from bot import keyboards as kb
from bot.states import MusicStates


def format_duration(seconds) -> str:
    try:
        total = int(seconds or 0)
    except Exception:
        total = 0
    if total <= 0:
        return ""
    if total >= 3600:
        return "%d:%02d:%02d" % (total // 3600, (total % 3600) // 60, total % 60)
    return "%d:%02d" % (total // 60, total % 60)


def track_line(track: dict) -> str:
    title = html.escape(str(track.get("title") or ""))
    performer = track.get("performer")
    if performer:
        title = title + " - " + html.escape(str(performer))
    duration = track.get("duration") or 0
    dur_text = format_duration(duration)
    if dur_text:
        title = title + " " + dur_text
    return title


def music_message_text(query: str, tracks: list, page: int) -> str:
    lines = ["\U0001F50D " + html.escape(str(query)), ""]
    start = (page - 1) * 10
    for i, track in enumerate(tracks[start:start + 10], start=1):
        lines.append(str(i) + ". " + track_line(track))
    return "\n".join(lines)


async def open_music_results(
    bot,
    state: FSMContext,
    chat_id,
    message_id,
    sid: str,
    query: str,
    tracks: list,
) -> None:
    pages = max(1, -(-len(tracks) // 10))
    page_tracks = tracks[:10]
    text = music_message_text(query, page_tracks, 1)
    await state.set_state(MusicStates.RESULTS)
    await state.update_data(
        {
            "sid": sid,
            "chat_id": chat_id,
            "message_id": message_id,
            "tracks": tracks,
            "page": 1,
            "query": query,
        }
    )
    await bot.edit_message_text(
        chat_id=chat_id,
        message_id=message_id,
        text=text,
        reply_markup=kb.music_keyboard(sid, 1, pages),
    )

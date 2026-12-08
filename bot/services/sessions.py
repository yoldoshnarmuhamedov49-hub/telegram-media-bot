from __future__ import annotations

from typing import Any

from bot.database import create_session, get_session, update_session_data
from bot.models import SessionData


async def create_music_session(
    *,
    user_id: int,
    query: str,
    results: list[dict[str, Any]],
    source: str = "search",
    recognized: dict[str, Any] | None = None,
) -> str:
    return await create_session(
        user_id=user_id,
        kind="music",
        data={
            "query": query,
            "results": results,
            "page": 0,
            "source": source,
            "recognized": recognized or {},
        },
    )


async def get_owned_session(session_id: str, user_id: int, kind: str) -> SessionData | None:
    stored = await get_session(session_id, kind)
    if stored is None or stored.user_id != user_id:
        return None
    return stored


async def set_music_page(session_id: str, data: dict[str, Any], page: int) -> None:
    updated = dict(data)
    updated["page"] = page
    await update_session_data(session_id, updated)


async def create_download_session(*, user_id: int, info: dict[str, Any]) -> str:
    return await create_session(
        user_id=user_id,
        kind="download",
        data=info,
    )


async def create_media_session(
    *,
    user_id: int,
    file_id: str,
    media_type: str,
    title: str | None = None,
    performer: str | None = None,
    duration: int | None = None,
    sid: str | None = None,
    source_url: str | None = None,
    file_size: int | None = None,
) -> str:
    return await create_session(
        user_id=user_id,
        kind="media",
        data={
            "file_id": file_id,
            "media_type": media_type,
            "title": title or "",
            "performer": performer or "",
            "duration": duration or 0,
            "source_url": source_url or "",
            "file_size": file_size or 0,
        },
        sid=sid,
    )

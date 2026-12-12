from __future__ import annotations

import asyncio
import hashlib
import logging
import urllib.parse
from typing import Any

import aiohttp

from bot.services import downloader
from bot.services.ai_engine import AIIntent, normalize_query_text, understand_query
from bot.services.search_ranker import dedupe_results, rank_results

logger = logging.getLogger(__name__)

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


async def _search_musicbrainz(query: str) -> list[dict[str, Any]]:
    params = urllib.parse.urlencode({"query": query, "type": "recording", "fmt": "json", "limit": 20})
    url = "https://musicbrainz.org/search?" + params
    headers = {
        "User-Agent": "MelodyMusicStationBot/1.0 (Telegram music bot)",
        "Accept": "application/json",
    }
    timeout = aiohttp.ClientTimeout(total=8)
    async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
        async with session.get(url, allow_redirects=True) as response:
            if response.status != 200:
                return []
            payload = await response.json(content_type=None)
    recordings = payload.get("recordings") if isinstance(payload, dict) else None
    if not isinstance(recordings, list):
        return []
    results: list[dict[str, Any]] = []
    for item in recordings:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "")
        if not title:
            continue
        performer = ""
        credits = item.get("artist-credit")
        if isinstance(credits, list) and credits:
            first = credits[0]
            if isinstance(first, dict):
                artist = first.get("artist")
                if isinstance(artist, dict):
                    performer = str(artist.get("name") or "")
                if not performer:
                    performer = str(first.get("name") or "")
        try:
            duration = int(float(item.get("length") or 0)) // 1000
        except (TypeError, ValueError):
            duration = 0
        rec_id = str(item.get("id") or hashlib.sha256((title + performer).encode("utf-8")).hexdigest()[:16])
        results.append(
            {
                "id": f"mb:{rec_id}",
                "title": title,
                "performer": performer,
                "artist": performer,
                "duration": duration,
                "url": f"https://musicbrainz.org/recording/{rec_id}",
                "webpage_url": f"https://musicbrainz.org/recording/{rec_id}",
                "direct_url": None,
                "thumbnail": None,
                "source": "musicbrainz",
            }
        )
    return results


async def _search_itunes(query: str) -> list[dict[str, Any]]:
    params = urllib.parse.urlencode(
        {"term": query, "media": "music", "entity": "song", "limit": 20, "country": "US", "lang": "en_us"}
    )
    url = "https://itunes.apple.com/search?" + params
    headers = {"User-Agent": _USER_AGENT}
    timeout = aiohttp.ClientTimeout(total=8)
    async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
        async with session.get(url, allow_redirects=True) as response:
            if response.status != 200:
                return []
            payload = await response.json(content_type=None)
    items = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    results: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("trackName") or "")
        if not title:
            continue
        performer = str(item.get("artistName") or "")
        try:
            duration = int(float(item.get("trackTimeMillis") or 0)) // 1000
        except (TypeError, ValueError):
            duration = 0
        artwork = str(item.get("artworkUrl100") or "")
        if artwork:
            artwork = artwork.replace("100x100bb.jpg", "600x600bb.jpg")
        track_id = str(item.get("trackId") or hashlib.sha256((title + performer).encode("utf-8")).hexdigest()[:16])
        results.append(
            {
                "id": f"it:{track_id}",
                "title": title,
                "performer": performer,
                "artist": performer,
                "duration": duration,
                "url": str(item.get("trackViewUrl") or ""),
                "webpage_url": str(item.get("trackViewUrl") or ""),
                "direct_url": None,
                "thumbnail": artwork or None,
                "source": "itunes",
            }
        )
    return results


async def _metadata_results(query: str) -> list[dict[str, Any]]:
    gathered = await asyncio.gather(
        asyncio.wait_for(_search_musicbrainz(query), timeout=3.5),
        asyncio.wait_for(_search_itunes(query), timeout=3.5),
        return_exceptions=True,
    )
    merged: list[dict[str, Any]] = []
    for item in gathered:
        if isinstance(item, Exception):
            logger.debug("Metadata source failed: %s", item)
            continue
        if isinstance(item, list):
            merged.extend(item)
    return merged


async def search_music_intelligent(
    query: str,
    *,
    user_id: int | None = None,
    intent: AIIntent | None = None,
) -> tuple[list[dict[str, Any]], AIIntent]:
    clean_query = normalize_query_text(query)
    parsed = intent or await understand_query(clean_query, user_id=user_id)
    queries = parsed.queries or [clean_query]
    primary_query = queries[0] if queries else clean_query

    primary_task = asyncio.create_task(downloader.search_first_page(primary_query, limit=50))
    metadata_task = asyncio.create_task(_metadata_results(primary_query))
    (primary, background), metadata = await asyncio.gather(primary_task, metadata_task)
    if background is not None and len(primary) < 20:
        try:
            primary = await asyncio.wait_for(background, timeout=3)
        except Exception as exc:
            logger.debug("Intelligent search background completion skipped: %s", exc)
    collected: list[dict[str, Any]] = list(primary)
    if len(primary) < 20 and len(queries) > 1:
        extra_gathered = await asyncio.gather(
            *[downloader.search_music(extra, limit=30) for extra in queries[1:3]],
            return_exceptions=True,
        )
        for item in extra_gathered:
            if isinstance(item, list):
                collected.extend(item)
    collected.extend(metadata)
    ranked = rank_results(clean_query, parsed, dedupe_results(collected), limit=50)
    if user_id is not None:
        try:
            from bot.database import record_search_history

            await record_search_history(user_id, clean_query, parsed.intent, len(ranked))
        except Exception as exc:
            logger.debug("Search history record failed: %s", exc)
    return ranked, parsed


async def search_for_playlist(intent: AIIntent, *, user_id: int | None = None) -> list[dict[str, Any]]:
    results, _parsed = await search_music_intelligent(intent.raw_text, user_id=user_id, intent=intent)
    return results[: max(1, min(50, int(intent.count or 10)))]

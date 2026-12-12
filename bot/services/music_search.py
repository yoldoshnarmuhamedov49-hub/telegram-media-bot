from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import os
import time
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


async def _get_json_retry(
    url: str,
    *,
    headers: dict[str, str],
    params: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    timeout = aiohttp.ClientTimeout(total=8)
    for attempt in range(2):
        try:
            async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
                async with session.get(url, params=params, allow_redirects=True) as response:
                    if response.status == 429 or response.status >= 500:
                        if attempt == 0:
                            await asyncio.sleep(0.5)
                            continue
                        logger.debug("Metadata GET temporary failure status=%s", response.status)
                        return None
                    if response.status != 200:
                        return None
                    parsed = await response.json(content_type=None)
                    return parsed if isinstance(parsed, dict) else None
        except Exception as exc:
            logger.debug("Metadata GET failed: %s", exc)
            if attempt == 0:
                await asyncio.sleep(0.5)
                continue
            return None
    return None


_SPOTIFY_TOKEN_CACHE: dict[str, Any] = {"access_token": "", "expires_at": 0.0}


async def _spotify_access_token(client_id: str, client_secret: str) -> str | None:
    now = time.time()
    cached = str(_SPOTIFY_TOKEN_CACHE.get("access_token") or "")
    expires_at = float(_SPOTIFY_TOKEN_CACHE.get("expires_at") or 0)
    if cached and expires_at > now + 30:
        return cached
    credentials = base64.b64encode(f"{client_id}:{client_secret}".encode("utf-8")).decode("ascii")
    headers = {
        "Authorization": f"Basic {credentials}",
        "Content-Type": "application/x-www-form-urlencoded",
        "User-Agent": _USER_AGENT,
    }
    timeout = aiohttp.ClientTimeout(total=10)
    try:
        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            async with session.post(
                "https://accounts.spotify.com/api/token",
                data={"grant_type": "client_credentials"},
            ) as response:
                if response.status != 200:
                    return None
                payload = await response.json(content_type=None)
    except Exception as exc:
        logger.debug("Spotify token request failed: %s", exc)
        return None
    token = str(payload.get("access_token") or "") if isinstance(payload, dict) else ""
    if not token:
        return None
    try:
        expires_in = int(payload.get("expires_in") or 3600)
    except (TypeError, ValueError):
        expires_in = 3600
    _SPOTIFY_TOKEN_CACHE["access_token"] = token
    _SPOTIFY_TOKEN_CACHE["expires_at"] = now + expires_in
    return token


async def _search_spotify(query: str) -> list[dict[str, Any]]:
    client_id = (os.getenv("SPOTIFY_CLIENT_ID") or "").strip()
    client_secret = (os.getenv("SPOTIFY_CLIENT_SECRET") or "").strip()
    if not client_id or not client_secret:
        return []
    token = await _spotify_access_token(client_id, client_secret)
    if not token:
        return []
    payload = await _get_json_retry(
        "https://api.spotify.com/v1/search",
        headers={"Authorization": f"Bearer {token}", "User-Agent": _USER_AGENT},
        params={"q": query, "type": "track", "limit": 20},
    )
    tracks_obj = payload.get("tracks") if isinstance(payload, dict) else None
    items = tracks_obj.get("items") if isinstance(tracks_obj, dict) else None
    if not isinstance(items, list):
        return []
    results: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("name") or "")
        if not title:
            continue
        artists = item.get("artists") if isinstance(item.get("artists"), list) else []
        performer = ", ".join(
            str(artist.get("name") or "") for artist in artists if isinstance(artist, dict)
        )
        album = item.get("album") if isinstance(item.get("album"), dict) else {}
        images = album.get("images") if isinstance(album.get("images"), list) else []
        thumbnail = None
        if images and isinstance(images[0], dict):
            thumbnail = images[0].get("url")
        external = item.get("external_urls") if isinstance(item.get("external_urls"), dict) else {}
        try:
            duration = int(float(item.get("duration_ms") or 0)) // 1000
        except (TypeError, ValueError):
            duration = 0
        track_id = str(item.get("id") or hashlib.sha256((title + performer).encode("utf-8")).hexdigest()[:16])
        results.append(
            {
                "id": f"sp:{track_id}",
                "title": title,
                "performer": performer,
                "artist": performer,
                "duration": duration,
                "url": str(external.get("spotify") or item.get("uri") or ""),
                "webpage_url": str(external.get("spotify") or ""),
                "direct_url": None,
                "thumbnail": thumbnail,
                "album": str(album.get("name") or ""),
                "source": "spotify",
            }
        )
    return results


async def _search_youtube_data(query: str) -> list[dict[str, Any]]:
    api_key = (os.getenv("YOUTUBE_API_KEY") or "").strip()
    if not api_key:
        return []
    payload = await _get_json_retry(
        "https://www.googleapis.com/youtube/v3/search",
        headers={"User-Agent": _USER_AGENT},
        params={
            "part": "snippet",
            "q": query,
            "type": "video",
            "maxResults": 20,
            "key": api_key,
        },
    )
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    results: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        video_obj = item.get("id") if isinstance(item.get("id"), dict) else {}
        video_id = str(video_obj.get("videoId") or "")
        snippet = item.get("snippet") if isinstance(item.get("snippet"), dict) else {}
        title = str(snippet.get("title") or "")
        if not title or not video_id:
            continue
        thumbs = snippet.get("thumbnails") if isinstance(snippet.get("thumbnails"), dict) else {}
        thumb_obj = thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}
        thumbnail = thumb_obj.get("url") if isinstance(thumb_obj, dict) else None
        url = f"https://www.youtube.com/watch?v={video_id}"
        results.append(
            {
                "id": f"yt:{video_id}",
                "title": title,
                "performer": str(snippet.get("channelTitle") or ""),
                "artist": str(snippet.get("channelTitle") or ""),
                "duration": 0,
                "url": url,
                "webpage_url": url,
                "direct_url": None,
                "thumbnail": thumbnail,
                "album": "",
                "source": "youtube",
            }
        )
    return results


async def _search_musicbrainz(query: str) -> list[dict[str, Any]]:
    payload = await _get_json_retry(
        "https://musicbrainz.org/search",
        headers={
            "User-Agent": "MelodyMusicStationBot/1.0 (Telegram music bot)",
            "Accept": "application/json",
        },
        params={"query": query, "type": "recording", "fmt": "json", "limit": 20},
    )
    if payload is None:
        return []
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
        album_name = ""
        releases = item.get("releases")
        if isinstance(releases, list) and releases and isinstance(releases[0], dict):
            album_name = str(releases[0].get("title") or "")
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
                "album": album_name,
                "source": "musicbrainz",
            }
        )
    return results


async def _search_itunes(query: str) -> list[dict[str, Any]]:
    payload = await _get_json_retry(
        "https://itunes.apple.com/search",
        headers={"User-Agent": _USER_AGENT},
        params={"term": query, "media": "music", "entity": "song", "limit": 20, "country": "US", "lang": "en_us"},
    )
    if payload is None:
        return []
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
                "album": str(item.get("collectionName") or ""),
                "source": "itunes",
            }
        )
    return results


async def _metadata_results(query: str) -> list[dict[str, Any]]:
    gathered = await asyncio.gather(
        asyncio.wait_for(_search_musicbrainz(query), timeout=3.5),
        asyncio.wait_for(_search_itunes(query), timeout=3.5),
        asyncio.wait_for(_search_spotify(query), timeout=3.5),
        asyncio.wait_for(_search_youtube_data(query), timeout=3.5),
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

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import shutil
import subprocess
import urllib.parse
from pathlib import Path
from typing import Any

import aiohttp
from cachetools import TTLCache
from yt_dlp import YoutubeDL

from bot.config import load_config
from bot.constants import (
    AUDIO_EXTENSIONS,
    IMAGE_EXTENSIONS,
    MAX_UPLOAD_SIZE,
    SEARCH_LIMIT,
    VIDEO_EXTENSIONS,
)
from bot.services.search_ranker import rank_results

logger = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

_config = load_config()


class MediaDownloadError(RuntimeError):
    pass


class FileTooLargeError(MediaDownloadError):
    pass


def _base_opts(youtube: bool = False, impersonate: bool | None = None) -> dict[str, Any]:
    if impersonate is None:
        impersonate = youtube
    options: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "socket_timeout": 30,
        "retries": 3,
        "fragment_retries": 3,
        "extractor_retries": 2,
        "file_access_retries": 2,
        "nocheckcertificate": False,
        "restrictfilenames": True,
        "trim_file_name": 80,
        "noplaylist": True,
        "geo_bypass": True,
        "http_headers": {
            "User-Agent": USER_AGENT,
            "Accept-Language": "en-US,en;q=0.9",
        },
    }
    if _config.cookies_path.exists() and _config.cookies_path.stat().st_size > 0:
        options["cookiefile"] = str(_config.cookies_path)
    if impersonate:
        try:
            import curl_cffi  # noqa: F401
            from yt_dlp.networking.impersonate import ImpersonateTarget

            options["impersonate"] = ImpersonateTarget(client="chrome")
        except Exception as exc:
            logger.debug("Impersonation unavailable: %s", exc)
    if shutil.which("deno"):
        options["js_runtimes"] = {"deno": {}}
    elif shutil.which("node"):
        options["js_runtimes"] = {"node": {}}
    if youtube:
        options["extractor_args"] = {
            "youtube": {"player_client": ["android_vr", "ios", "tv_embedded"]}
        }
    return options


def _best_thumbnail(entry: dict[str, Any]) -> str | None:
    thumbnails = entry.get("thumbnails") or []
    if thumbnails:
        sorted_thumbs = sorted(
            (thumb for thumb in thumbnails if thumb.get("url")),
            key=lambda thumb: (thumb.get("width") or 0) * (thumb.get("height") or 0),
            reverse=True,
        )
        if sorted_thumbs:
            return sorted_thumbs[0]["url"]
    return entry.get("thumbnail")


def _clean_uploader(value: str | None) -> str:
    if not value:
        return ""
    cleaned = str(value).strip()
    cleaned = cleaned.removesuffix(" - Topic")
    return cleaned


def _duration_int(value: Any) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def _result_key(result: dict[str, Any]) -> str:
    source = str(result.get("source") or "")
    rid = str(result.get("id") or "")
    if rid:
        return f"{source}:{rid}".lower()
    title = str(result.get("title") or "").strip().lower()
    performer = str(result.get("performer") or result.get("artist") or "").strip().lower()
    return f"{title}|{performer}"


def _search_soundcloud_sync_once(query: str, impersonate: bool = False) -> list[dict[str, Any]]:
    options = _base_opts(youtube=False, impersonate=impersonate)
    options.update(
        {
            "extract_flat": "in_playlist",
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "playlistend": 25,
            "socket_timeout": 6,
        }
    )
    with YoutubeDL(options) as ydl:
        info = ydl.extract_info(f"scsearch25:{query}", download=False)
    if not info:
        return []
    results: list[dict[str, Any]] = []
    for entry in info.get("entries") or []:
        if not entry:
            continue
        try:
            dur = int(float(entry.get("duration") or 0))
        except (TypeError, ValueError):
            dur = 0
        if dur == 30:
            continue
        if not (dur == 0 or 31 <= dur <= 1800):
            continue
        webpage_url = entry.get("webpage_url") or entry.get("url") or ""
        if not webpage_url:
            continue
        raw_id = str(entry.get("id") or hashlib.sha256(webpage_url.encode("utf-8")).hexdigest()[:16])
        performer = _clean_uploader(entry.get("uploader") or entry.get("channel") or entry.get("creator") or "")
        results.append(
            {
                "id": f"sc:{raw_id}",
                "title": str(entry.get("title") or "Noma'lum"),
                "performer": performer,
                "artist": performer,
                "duration": dur,
                "url": webpage_url,
                "webpage_url": webpage_url,
                "direct_url": None,
                "thumbnail": _best_thumbnail(entry),
                "album": str(entry.get("album") or ""),
                "source": "soundcloud",
            }
        )
    return results


def _search_soundcloud_sync(query: str) -> list[dict[str, Any]]:
    try:
        return _search_soundcloud_sync_once(query, impersonate=False)
    except Exception as exc:
        logger.debug("SoundCloud plain search failed, retrying impersonated: %s", exc)
        return _search_soundcloud_sync_once(query, impersonate=True)


def _search_youtube_music_sync(query: str) -> list[dict[str, Any]]:
    from ytmusicapi import YTMusic

    raw = YTMusic().search(query, filter="songs", limit=20)
    songs: list[Any] = []
    if isinstance(raw, dict):
        for value in raw.values():
            if isinstance(value, list):
                songs.extend(value)
    elif isinstance(raw, list):
        songs = raw
    results: list[dict[str, Any]] = []
    for item in songs:
        if not isinstance(item, dict):
            continue
        video_id = str(item.get("videoId") or item.get("video_id") or "")
        title = str(item.get("title") or "")
        if not title:
            continue
        artists_raw = item.get("artists") or []
        artist_names: list[str] = []
        if isinstance(artists_raw, list):
            for artist in artists_raw:
                if isinstance(artist, dict):
                    name = str(artist.get("name") or artist.get("title") or "").strip()
                else:
                    name = str(artist or "").strip()
                if name:
                    artist_names.append(name)
        performer = ", ".join(artist_names)
        duration = _duration_int(item.get("duration_seconds") or item.get("duration") or 0)
        url = f"https://www.youtube.com/watch?v={video_id}" if video_id else ""
        album_obj = item.get("album")
        album_name = str(album_obj.get("name") or "") if isinstance(album_obj, dict) else str(album_obj or "")
        thumbnails = item.get("thumbnails") or []
        thumbnail = None
        if isinstance(thumbnails, list) and thumbnails:
            last_thumb = thumbnails[-1]
            if isinstance(last_thumb, dict):
                thumbnail = last_thumb.get("url")
        results.append(
            {
                "id": f"yt:{video_id}" if video_id else f"yt:{hashlib.sha256((title + performer).encode('utf-8')).hexdigest()[:16]}",
                "title": title,
                "performer": performer,
                "artist": performer,
                "duration": duration,
                "url": url,
                "webpage_url": url,
                "direct_url": None,
                "thumbnail": thumbnail,
                "album": album_name,
                "source": "youtube",
            }
        )
    return results


def _search_youtube_web_sync(query: str) -> list[dict[str, Any]]:
    options = _base_opts(youtube=True)
    options.update(
        {
            "extract_flat": "in_playlist",
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "playlistend": 20,
            "socket_timeout": 8,
        }
    )
    with YoutubeDL(options) as ydl:
        info = ydl.extract_info(f"ytsearch20:{query}", download=False)
    if not info:
        return []
    results: list[dict[str, Any]] = []
    for entry in info.get("entries") or []:
        if not entry:
            continue
        title = str(entry.get("title") or "")
        if not title:
            continue
        video_id = str(entry.get("id") or "")
        webpage_url = entry.get("webpage_url") or entry.get("url") or ""
        if not webpage_url and video_id:
            webpage_url = f"https://www.youtube.com/watch?v={video_id}"
        performer = _clean_uploader(entry.get("uploader") or entry.get("channel") or "")
        results.append(
            {
                "id": f"yt:{video_id}" if video_id else f"yt:{hashlib.sha256(webpage_url.encode('utf-8')).hexdigest()[:16]}",
                "title": title,
                "performer": performer,
                "artist": performer,
                "duration": _duration_int(entry.get("duration")),
                "url": webpage_url,
                "webpage_url": webpage_url,
                "direct_url": None,
                "thumbnail": _best_thumbnail(entry),
                "album": str(entry.get("album") or ""),
                "source": "youtube",
            }
        )
    return results


def _parse_hitmotop_duration(text: str | None) -> int:
    if not text:
        return 0
    match = re.search(r"(\d+):(\d{2})(?::(\d{2}))?", text.strip())
    if not match:
        return 0
    if match.group(3):
        return int(match.group(1)) * 3600 + int(match.group(2)) * 60 + int(match.group(3))
    return int(match.group(1)) * 60 + int(match.group(2))


def _parse_hitmotop_html(html_text: str | bytes) -> list[dict[str, Any]]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html_text, "lxml")
    results: list[dict[str, Any]] = []
    items = soup.select("li.tracks__item")
    if not items:
        items = soup.select("[data-musmeta]")
    for item in items:
        meta_raw = item.get("data-musmeta")
        holder = item
        if not meta_raw:
            child = item.find(attrs={"data-musmeta": True})
            if child is not None:
                meta_raw = child.get("data-musmeta")
                holder = child
        meta: dict[str, Any] = {}
        if meta_raw:
            try:
                parsed = json.loads(str(meta_raw))
                if isinstance(parsed, dict):
                    meta = parsed
            except Exception:
                meta = {}
        artist = str(meta.get("artist") or meta.get("performer") or meta.get("author") or "")
        album_name = str(meta.get("album") or "")
        title = str(meta.get("title") or meta.get("name") or "")
        direct_url = ""
        for key in ("url", "mp3", "link", "file", "audio"):
            value = meta.get(key)
            if value:
                direct_url = str(value)
                break
        if not artist:
            node = item.select_one(".track__artist") or holder.select_one(".track__artist")
            if node:
                artist = node.get_text(" ", strip=True)
        if not title:
            node = item.select_one(".track__title") or holder.select_one(".track__title")
            if node:
                title = node.get_text(" ", strip=True)
        if not direct_url:
            for anchor in item.find_all("a", href=True):
                href = str(anchor.get("href") or "")
                if ".mp3" in href.lower():
                    direct_url = href
                    break
        if direct_url.startswith("/"):
            direct_url = "https://rus.hitmotop.com" + direct_url
        duration = _duration_int(meta.get("duration") or meta.get("length") or 0)
        if not duration:
            time_node = item.select_one(".track__fulltime") or holder.select_one(".track__fulltime")
            if time_node:
                duration = _parse_hitmotop_duration(time_node.get_text(" ", strip=True))
        if not title:
            continue
        track_key_source = f"{artist} {title} {direct_url}"
        results.append(
            {
                "id": "hm:" + hashlib.sha256(track_key_source.encode("utf-8")).hexdigest()[:16],
                "title": title,
                "performer": artist,
                "artist": artist,
                "duration": duration,
                "url": direct_url or "https://rus.hitmotop.com/search?q=" + urllib.parse.quote(title),
                "webpage_url": direct_url,
                "direct_url": direct_url or None,
                "thumbnail": None,
                "album": album_name,
                "source": "hitmotop",
            }
        )
    return results


async def _fetch_hitmotop_bytes(query: str) -> bytes:
    url = "https://rus.hitmotop.com/search?q=" + urllib.parse.quote(query)
    try:
        from curl_cffi.requests import AsyncSession

        async with AsyncSession(impersonate="chrome", timeout=5) as session:
            response = await session.get(url)
            content = getattr(response, "content", b"")
            if isinstance(content, bytes) and content:
                return content
            text = getattr(response, "text", "")
            if isinstance(text, str) and text:
                return text.encode("utf-8", errors="ignore")
    except Exception as exc:
        logger.debug("Hitmotop curl_cffi failed, falling back to aiohttp: %s", exc)
    headers = {"User-Agent": USER_AGENT, "Accept-Language": "ru-RU,ru;q=0.9"}
    timeout = aiohttp.ClientTimeout(total=6)
    async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
        async with session.get(url, allow_redirects=True) as response:
            return await response.read()


async def _fetch_hitmotop_html(query: str) -> str:
    raw = await _fetch_hitmotop_bytes(query)
    return raw.decode("utf-8", errors="ignore")


async def _search_hitmotop(query: str) -> list[dict[str, Any]]:
    html_bytes = await _fetch_hitmotop_bytes(query)
    if not html_bytes:
        return []
    return await asyncio.to_thread(_parse_hitmotop_html, html_bytes)


async def _search_deezer(query: str) -> list[dict[str, Any]]:
    url = "https://api.deezer.com/search?q=" + urllib.parse.quote(query) + "&limit=20"
    headers = {"User-Agent": USER_AGENT}
    timeout = aiohttp.ClientTimeout(total=8)
    async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
        async with session.get(url, allow_redirects=True) as response:
            if response.status != 200:
                return []
            payload = await response.json(content_type=None)
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        return []
    results: list[dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "")
        if not title:
            continue
        artist_obj = item.get("artist") if isinstance(item.get("artist"), dict) else {}
        performer = str(artist_obj.get("name") or item.get("artist") or "")
        album = item.get("album") if isinstance(item.get("album"), dict) else {}
        thumbnail = album.get("cover_medium") or album.get("cover") or item.get("preview")
        track_id = str(item.get("id") or hashlib.sha256((title + performer).encode("utf-8")).hexdigest()[:16])
        results.append(
            {
                "id": f"dz:{track_id}",
                "title": title,
                "performer": performer,
                "artist": performer,
                "duration": _duration_int(item.get("duration")),
                "url": str(item.get("link") or ""),
                "webpage_url": str(item.get("link") or ""),
                "direct_url": None,
                "thumbnail": thumbnail,
                "album": str(album.get("title") or ""),
                "source": "deezer",
            }
        )
    return results


async def _search_audius(query: str) -> list[dict[str, Any]]:
    query_string = urllib.parse.urlencode(
        {"query": query, "limit": 20, "app_name": "MelodyMusicBot"}
    )
    url = "https://discoveryprovider.audius.co/v1/tracks/search?" + query_string
    headers = {"User-Agent": USER_AGENT}
    timeout = aiohttp.ClientTimeout(total=8)
    async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
        async with session.get(url, allow_redirects=True) as response:
            if response.status != 200:
                return []
            payload = await response.json(content_type=None)
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        return []
    results: list[dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "")
        if not title:
            continue
        user_obj = item.get("user") if isinstance(item.get("user"), dict) else {}
        performer = str(user_obj.get("name") or item.get("artist") or "")
        artwork = item.get("artwork") if isinstance(item.get("artwork"), dict) else {}
        album_obj = item.get("album")
        album_name = str(album_obj.get("name") or album_obj.get("title") or "") if isinstance(album_obj, dict) else str(album_obj or "")
        thumbnail = artwork.get("150x150") or artwork.get("480x480") or item.get("artwork_url")
        raw_id = str(item.get("id") or "")
        track_id = raw_id or hashlib.sha256((title + performer).encode("utf-8")).hexdigest()[:16]
        stream_url = (
            f"https://discoveryprovider.audius.co/v1/tracks/{raw_id}/stream?app_name=MelodyMusicBot"
            if raw_id
            else None
        )
        permalink = str(item.get("permalink") or "")
        if permalink.startswith("/"):
            permalink = "https://audius.co" + permalink
        results.append(
            {
                "id": f"au:{track_id}",
                "title": title,
                "performer": performer,
                "artist": performer,
                "duration": _duration_int(item.get("duration")),
                "url": permalink,
                "webpage_url": permalink,
                "direct_url": stream_url,
                "thumbnail": thumbnail,
                "album": album_name,
                "source": "audius",
            }
        )
    return results


def _merge_results(source_lists: list[list[dict[str, Any]]], limit: int) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    max_len = max((len(items) for items in source_lists), default=0)
    for index in range(max_len):
        for items in source_lists:
            if index >= len(items):
                continue
            result = items[index]
            key = _result_key(result)
            if key in seen:
                continue
            seen.add(key)
            merged.append(result)
            if len(merged) >= limit:
                return merged
    return merged


SEARCH_CACHE_TTL_SECONDS = 15 * 60
_SEARCH_CACHE: TTLCache[str, list[dict[str, Any]]] = TTLCache(
    maxsize=200,
    ttl=SEARCH_CACHE_TTL_SECONDS,
)
_SOURCE_ORDER = ("hitmotop", "youtube", "soundcloud", "deezer", "audius", "youtube_web")


def _normalize_query(query: str) -> str:
    return " ".join(str(query or "").split())[:300]


def _cache_get(query_key: str) -> list[dict[str, Any]] | None:
    try:
        results = _SEARCH_CACHE.get(query_key)
    except Exception as exc:
        logger.debug("Search cache get failed: %s", exc)
        return None
    if results is None:
        return None
    return [dict(item) for item in results]


def _cache_set(query: str, results: list[dict[str, Any]]) -> None:
    if len(results) < 10:
        return
    _SEARCH_CACHE[query] = [dict(item) for item in results]


def clear_search_cache() -> None:
    _SEARCH_CACHE.clear()


def _source_tasks(query: str) -> dict[str, asyncio.Task[list[dict[str, Any]]]]:
    return {
        "soundcloud": asyncio.create_task(asyncio.to_thread(_search_soundcloud_sync, query)),
        "hitmotop": asyncio.create_task(_search_hitmotop(query)),
        "youtube": asyncio.create_task(asyncio.to_thread(_search_youtube_music_sync, query)),
        "deezer": asyncio.create_task(_search_deezer(query)),
        "audius": asyncio.create_task(_search_audius(query)),
        "youtube_web": asyncio.create_task(asyncio.to_thread(_search_youtube_web_sync, query)),
    }


def _cancel_and_consume(task: asyncio.Task) -> None:
    if task.done():
        if not task.cancelled():
            task.exception()
        return
    task.cancel()

    def _consume(done_task: asyncio.Task) -> None:
        if not done_task.cancelled():
            done_task.exception()

    task.add_done_callback(_consume)


def _finished_result(task: asyncio.Task[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    if task.cancelled():
        return []
    exc = task.exception()
    if exc is not None:
        logger.warning("Music source failed: %s", exc)
        return []
    result = task.result()
    return result if isinstance(result, list) else []


def _ordered_lists(by_name: dict[str, list[dict[str, Any]]]) -> list[list[dict[str, Any]]]:
    return [by_name.get(name, []) for name in _SOURCE_ORDER]


async def _complete_search(
    query_key: str,
    first_by_name: dict[str, list[dict[str, Any]]],
    pending_by_name: dict[str, asyncio.Task[list[dict[str, Any]]]],
    limit: int,
) -> list[dict[str, Any]]:
    by_name = dict(first_by_name)
    if pending_by_name:
        done_names, pending_names = await asyncio.wait(
            set(pending_by_name.values()),
            timeout=8,
        )
        for name, task in pending_by_name.items():
            if task in done_names:
                by_name[name] = _finished_result(task)
            else:
                _cancel_and_consume(task)
                by_name[name] = []
        _ = pending_names
    merged = rank_results(query_key, None, _merge_results(_ordered_lists(by_name), limit), limit=limit)
    _cache_set(query_key, merged)
    return merged


async def search_first_page(
    query: str, limit: int = SEARCH_LIMIT
) -> tuple[list[dict[str, Any]], asyncio.Task[list[dict[str, Any]]] | None]:
    clean_query = _normalize_query(query)
    if not clean_query:
        return [], None
    query_key = clean_query.lower()
    cached = _cache_get(query_key)
    if cached is not None:
        return cached[:limit], None

    tasks = _source_tasks(clean_query)
    done, pending = await asyncio.wait(set(tasks.values()), timeout=1.2)
    by_name: dict[str, list[dict[str, Any]]] = {}
    pending_by_name: dict[str, asyncio.Task[list[dict[str, Any]]]] = {}
    for name, task in tasks.items():
        if task in done:
            by_name[name] = _finished_result(task)
        else:
            pending_by_name[name] = task
    merged = rank_results(clean_query, None, _merge_results(_ordered_lists(by_name), limit), limit=limit)
    if pending_by_name and len(merged) >= 5:
        background = asyncio.create_task(
            _complete_search(query_key, by_name, pending_by_name, limit)
        )
        return merged, background
    if pending_by_name:
        done2, _pending2 = await asyncio.wait(set(pending_by_name.values()), timeout=1.5)
        for name, task in pending_by_name.items():
            if task in done2:
                by_name[name] = _finished_result(task)
            else:
                _cancel_and_consume(task)
                by_name[name] = []
        merged = rank_results(clean_query, None, _merge_results(_ordered_lists(by_name), limit), limit=limit)
    if len(merged) < 5:
        second_tasks = _source_tasks(clean_query)
        done3, _pending3 = await asyncio.wait(set(second_tasks.values()), timeout=5)
        second_by_name: dict[str, list[dict[str, Any]]] = {}
        for name, task in second_tasks.items():
            if task in done3:
                second_by_name[name] = _finished_result(task)
            else:
                _cancel_and_consume(task)
        second_merged = _merge_results(_ordered_lists(second_by_name), limit)
        merged = rank_results(clean_query, None, _merge_results([merged, second_merged], limit), limit=limit)
    _cache_set(query_key, merged)
    return merged, None


async def search_music(query: str, limit: int = SEARCH_LIMIT) -> list[dict[str, Any]]:
    clean_query = _normalize_query(query)
    if not clean_query:
        return []
    limit_value = max(1, int(limit or SEARCH_LIMIT))
    query_key = clean_query.lower()
    cached = _cache_get(query_key)
    if cached is not None:
        return cached[:limit_value]

    results, background = await search_first_page(clean_query, limit=limit_value)
    if background is None:
        return results
    try:
        return await asyncio.wait_for(background, timeout=6)
    except Exception as exc:
        logger.debug("Background search completion failed: %s", exc)
        return results


async def search(query: str, limit: int = SEARCH_LIMIT) -> list[dict[str, Any]]:
    return await search_music(query, limit=limit)


def _summarize_info(info: dict[str, Any] | None) -> dict[str, Any]:
    if not info:
        raise MediaDownloadError("Video ma'lumotlarini olishning imkoni bo'lmadi.")
    if info.get("_type") == "playlist" and info.get("entries"):
        entries = [entry for entry in info["entries"] if entry]
        if not entries:
            raise MediaDownloadError("Video topilmadi.")
        info = entries[0]
    duration = _duration_int(info.get("duration"))
    return {
        "id": str(info.get("id") or ""),
        "title": str(info.get("title") or "Video"),
        "uploader": _clean_uploader(info.get("uploader") or info.get("channel")),
        "duration": duration,
        "thumbnail": _best_thumbnail(info),
        "url": info.get("webpage_url") or info.get("original_url") or "",
        "extractor": str(info.get("extractor_key") or info.get("extractor") or ""),
    }


def _get_info_sync(url: str) -> dict[str, Any]:
    options = _base_opts()
    options["noplaylist"] = True
    with YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=False)
    return _summarize_info(info)


async def get_info(url: str) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(_get_info_sync, url)
    except MediaDownloadError:
        raise
    except Exception as exc:
        raise MediaDownloadError(str(exc)) from exc


def _find_largest(directory: str, extensions: set[str]) -> Path | None:
    candidates = [
        path
        for path in Path(directory).iterdir()
        if path.is_file()
        and path.suffix.lower() in extensions
        and not path.name.endswith((".part", ".ytdl"))
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_size)


def _run_ffmpeg(args: list[str], timeout: int = 180) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    if result.returncode != 0:
        raise MediaDownloadError(result.stderr.strip()[-500:] or "ffmpeg xatosi.")
    return result


def extract_mp3(video_path: Path, output_path: Path) -> Path:
    _run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(video_path),
            "-vn",
            "-acodec",
            "libmp3lame",
            "-q:a",
            "4",
            "-id3v2_version",
            "3",
            str(output_path),
        ]
    )
    if not output_path.exists() or output_path.stat().st_size == 0:
        raise MediaDownloadError("MP3 fayl yaratilmadi.")
    return output_path


def _download_video_sync(url: str, height: int, directory: str) -> tuple[Path, dict[str, Any]]:
    if height >= 720:
        fmt = "bestvideo[height<=720][filesize_approx<45M]+bestaudio/best[height<=720]/best"
    elif height <= 360:
        fmt = "bestvideo[height<=360]+bestaudio/best[height<=360]/best"
    else:
        fmt = f"bestvideo[height<={height}]+bestaudio/best[height<={height}]/best"
    options = _base_opts(youtube=True)
    options.update(
        {
            "format": fmt,
            "merge_output_format": "mp4",
            "outtmpl": str(Path(directory) / "video-%(id)s.%(ext)s"),
            "noplaylist": True,
            "overwrites": True,
            "max_filesize": MAX_UPLOAD_SIZE,
            "writethumbnail": False,
        }
    )
    try:
        with YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=True)
    except Exception as exc:
        message = str(exc).lower()
        if "max-filesize" in message or "larger than max" in message:
            raise FileTooLargeError("Fayl 50 MB limitidan katta.") from exc
        raise MediaDownloadError(str(exc)) from exc
    summary = _summarize_info(info)
    path = _find_largest(directory, VIDEO_EXTENSIONS)
    if path is None:
        raise MediaDownloadError("Video fayl yuklanmadi.")
    if path.stat().st_size > MAX_UPLOAD_SIZE:
        path.unlink(missing_ok=True)
        raise FileTooLargeError("Fayl 50 MB limitidan katta.")
    return path, summary


async def download_video(url: str, height: int, directory: str) -> tuple[Path, dict[str, Any]]:
    return await asyncio.to_thread(_download_video_sync, url, height, directory)


def _download_audio_sync(url: str, directory: str, youtube: bool = False) -> tuple[Path, dict[str, Any]]:
    options = _base_opts(youtube=youtube)
    options.update(
        {
            "format": "bestaudio[ext=m4a]/bestaudio[ext=mp3]/bestaudio/best",
            "outtmpl": str(Path(directory) / "audio-%(id)s.%(ext)s"),
            "noplaylist": True,
            "overwrites": True,
            "max_filesize": MAX_UPLOAD_SIZE,
            "writethumbnail": False,
        }
    )
    try:
        with YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=True)
    except Exception as exc:
        message = str(exc).lower()
        if "max-filesize" in message or "larger than max" in message:
            raise FileTooLargeError("Audio fayl 50 MB limitidan katta.") from exc
        raise MediaDownloadError(str(exc)) from exc
    summary = _summarize_info(info)
    path = _find_largest(directory, AUDIO_EXTENSIONS)
    if path is None:
        raise MediaDownloadError("Audio fayl yuklanmadi.")
    suffix = path.suffix.lower()
    if suffix in {".mp3", ".m4a"}:
        pass
    elif suffix == ".aac":
        converted = Path(directory) / "converted.m4a"
        _run_ffmpeg(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(path),
                "-vn",
                "-c",
                "copy",
                str(converted),
            ]
        )
        path.unlink(missing_ok=True)
        path = converted
    else:
        converted = Path(directory) / "converted.mp3"
        _run_ffmpeg(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(path),
                "-vn",
                "-acodec",
                "libmp3lame",
                "-q:a",
                "4",
                str(converted),
            ]
        )
        path.unlink(missing_ok=True)
        path = converted
    if path.stat().st_size > MAX_UPLOAD_SIZE:
        path.unlink(missing_ok=True)
        raise FileTooLargeError("Audio fayl 50 MB limitidan katta.")
    return path, summary


async def download_audio(url: str, directory: str) -> tuple[Path, dict[str, Any]]:
    return await asyncio.to_thread(_download_audio_sync, url, directory, False)


async def _download_direct_mp3(url: str, directory: str) -> Path:
    target = Path(directory) / "direct.mp3"
    data: bytes | None = None
    try:
        from curl_cffi.requests import AsyncSession

        async with AsyncSession(impersonate="chrome", timeout=20) as session:
            response = await session.get(url)
            content = getattr(response, "content", b"")
            if isinstance(content, bytes) and content:
                data = content
    except Exception as exc:
        logger.debug("Direct MP3 curl_cffi failed, trying aiohttp: %s", exc)
    if data is None:
        timeout = aiohttp.ClientTimeout(total=45)
        headers = {"User-Agent": USER_AGENT}
        async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
            async with session.get(url, allow_redirects=True) as response:
                if response.status != 200:
                    raise MediaDownloadError("Direct MP3 yuklab bo'lmadi.")
                chunks: list[bytes] = []
                size = 0
                async for chunk in response.content.iter_chunked(64 * 1024):
                    size += len(chunk)
                    if size > MAX_UPLOAD_SIZE:
                        raise FileTooLargeError("Audio fayl 50 MB limitidan katta.")
                    chunks.append(chunk)
                data = b"".join(chunks)
    if not data or len(data) < 50 * 1024:
        raise MediaDownloadError("Direct MP3 fayl juda kichik yoki bo'sh.")
    if len(data) > MAX_UPLOAD_SIZE:
        raise FileTooLargeError("Audio fayl 50 MB limitidan katta.")
    target.write_bytes(data)
    return target


def _result_summary(result: dict[str, Any], info: dict[str, Any] | None = None) -> dict[str, Any]:
    info = info or {}
    title = str(info.get("title") or result.get("title") or "Audio")
    performer = str(info.get("uploader") or result.get("performer") or result.get("artist") or "")
    duration = _duration_int(info.get("duration") or result.get("duration") or 0)
    return {
        "id": str(result.get("id") or info.get("id") or ""),
        "title": title,
        "performer": performer,
        "uploader": performer,
        "artist": performer,
        "duration": duration,
        "thumbnail": info.get("thumbnail") or result.get("thumbnail"),
        "url": str(result.get("url") or info.get("url") or ""),
        "source": str(result.get("source") or ""),
    }


def _audio_duration(path: Path) -> int:
    try:
        from mutagen import File as MutagenFile

        audio = MutagenFile(str(path))
        if audio is not None and getattr(audio, "info", None) is not None:
            return int(float(getattr(audio.info, "length", 0) or 0))
    except Exception as exc:
        logger.debug("Audio duration probe failed: %s", exc)
    return 0


def _ensure_full_length(path: Path, result: dict[str, Any]) -> None:
    expected = _duration_int(result.get("duration"))
    if expected <= 35:
        return
    probed = _audio_duration(path)
    if probed > 0 and probed < expected * 0.5 and expected - probed > 10:
        raise MediaDownloadError("Qisqa preview fayl yuklandi, to'liq trek topilmadi.")


async def _download_result_once(result: dict[str, Any], directory: str) -> tuple[Path, dict[str, Any]]:
    source = str(result.get("source") or "")
    url = str(result.get("url") or "")
    if source == "audius" and url.startswith("/"):
        url = "https://audius.co" + url
    if source == "audius":
        direct_url = str(result.get("direct_url") or "")
        if direct_url and "/stream" in direct_url:
            path = await _download_direct_mp3(direct_url, directory)
            _ensure_full_length(path, result)
            return path, _result_summary(result)
    if source == "hitmotop":
        direct_url = str(result.get("direct_url") or url or "")
        if direct_url:
            path = await _download_direct_mp3(direct_url, directory)
            _ensure_full_length(path, result)
            return path, _result_summary(result)
    if source == "youtube":
        path, info = await asyncio.to_thread(_download_audio_sync, url, directory, True)
        _ensure_full_length(path, result)
        return path, _result_summary(result, info)
    path, info = await asyncio.to_thread(_download_audio_sync, url, directory, False)
    _ensure_full_length(path, result)
    return path, _result_summary(result, info)


async def _download_fallback_once(result: dict[str, Any], directory: str) -> tuple[Path, dict[str, Any]]:
    performer = str(result.get("performer") or result.get("artist") or "").strip()
    title = str(result.get("title") or "").strip()
    query = f"{performer} {title}".strip() or title
    if not query:
        raise MediaDownloadError("Fallback uchun so'rov topilmadi.")
    priority = {"hitmotop": 0, "audius": 1, "soundcloud": 2, "youtube": 3}

    def _ordered(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        indexed = list(enumerate(items))
        indexed.sort(
            key=lambda pair: (
                0 if str(pair[1].get("id")) != str(result.get("id")) else 1,
                priority.get(str(pair[1].get("source") or ""), 4),
                pair[0],
            )
        )
        return [item for _index, item in indexed]

    async def _try_candidates(
        items: list[dict[str, Any]],
        tried: set[str],
        limit: int,
    ) -> tuple[tuple[Path, dict[str, Any]] | None, Exception | None]:
        last_exc: Exception | None = None
        attempted = 0
        for candidate in _ordered(items):
            if str(candidate.get("source") or "") == "deezer":
                continue
            candidate_id = str(candidate.get("id") or "")
            if candidate_id in tried:
                continue
            tried.add(candidate_id)
            attempted += 1
            if attempted > limit:
                break
            try:
                path, info = await _download_result_once(candidate, directory)
                merged = dict(info)
                if title:
                    merged["title"] = title
                if performer:
                    merged["performer"] = performer
                    merged["uploader"] = performer
                    merged["artist"] = performer
                return (path, merged), None
            except FileTooLargeError:
                raise
            except Exception as exc:
                last_exc = exc
                continue
        return None, last_exc

    candidates, bg_task = await search_first_page(query, limit=30)
    tried: set[str] = set()
    pair, last_exc = await _try_candidates(candidates, tried, limit=6)
    if pair is not None:
        return pair
    if bg_task is not None:
        try:
            full_candidates = await asyncio.wait_for(bg_task, timeout=6)
        except Exception as exc:
            logger.debug("Fallback background search skipped: %s", exc)
            full_candidates = []
        pair, last_exc2 = await _try_candidates(full_candidates, tried, limit=10)
        if pair is not None:
            return pair
        if last_exc2 is not None:
            last_exc = last_exc2
    raise MediaDownloadError(str(last_exc or "Fallback trek topilmadi."))


async def download_track(result: dict[str, Any], directory: str) -> tuple[Path, dict[str, Any]]:
    source = str(result.get("source") or "")
    if source == "hitmotop":
        try:
            return await _download_result_once(result, directory)
        except FileTooLargeError:
            raise
        except Exception:
            return await _download_fallback_once(result, directory)

    if source == "deezer":
        return await _download_fallback_once(result, directory)

    primary_task = asyncio.create_task(_download_result_once(result, directory))
    fallback_task = asyncio.create_task(_download_fallback_once(result, directory))
    tasks = (primary_task, fallback_task)
    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for task in tasks:
        if task in done and not task.cancelled() and task.exception() is None:
            for other in pending:
                _cancel_and_consume(other)
            return task.result()
    if pending:
        done2, _pending2 = await asyncio.wait(pending)
        for task in tasks:
            if task in done2 and not task.cancelled() and task.exception() is None:
                return task.result()
    primary_exc = None
    if primary_task.done() and not primary_task.cancelled():
        primary_exc = primary_task.exception()
    fallback_exc = None
    if fallback_task.done() and not fallback_task.cancelled():
        fallback_exc = fallback_task.exception()
    if isinstance(primary_exc, FileTooLargeError) or isinstance(fallback_exc, FileTooLargeError):
        raise FileTooLargeError("Audio fayl 50 MB limitidan katta.")
    raise MediaDownloadError(str(fallback_exc or primary_exc or "Audio yuklanmadi."))


def _download_media_sync(url: str, directory: str) -> list[Path]:
    fmt = (
        "best[ext=mp4][filesize<50M]/best[ext=mp4][filesize_approx<50M]/"
        "best[ext=mp4]/bestvideo[height<=720]+bestaudio/best"
    )
    options = _base_opts(impersonate=True)
    options.update(
        {
            "format": fmt,
            "merge_output_format": "mp4",
            "outtmpl": str(Path(directory) / "media-%(autonumber)s-%(id)s.%(ext)s"),
            "noplaylist": False,
            "ignoreerrors": True,
            "overwrites": True,
            "max_filesize": MAX_UPLOAD_SIZE,
            "writethumbnail": False,
            "writesubtitles": False,
            "writeinfojson": False,
        }
    )
    try:
        with YoutubeDL(options) as ydl:
            ydl.extract_info(url, download=True)
    except Exception as exc:
        logger.warning("yt-dlp media download failed for %s: %s", url, exc)
    files: list[Path] = []
    for path in sorted(Path(directory).iterdir()):
        if not path.is_file():
            continue
        if path.suffix.lower() not in VIDEO_EXTENSIONS | IMAGE_EXTENSIONS:
            continue
        if path.name.endswith((".part", ".ytdl")):
            continue
        if path.stat().st_size > MAX_UPLOAD_SIZE:
            continue
        files.append(path)
    return files[:10]


def _json_unescape(value: str) -> str:
    return (
        value.replace("\\/", "/")
        .replace("\\u0026", "&")
        .replace("\\u003D", "=")
        .replace("\\u0025", "%")
        .replace("\\u002F", "/")
    )


def _extract_meta_urls(page: str, url: str) -> list[str]:
    patterns = [
        r'<meta[^>]+(?:property|name)=["\']og:video(?::url|:secure_url)?["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']og:video(?::url|:secure_url)?["\']',
        r'<meta[^>]+(?:property|name)=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']og:image["\']',
        r'<meta[^>]+(?:property|name)=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'<video[^>]+src=["\']([^"\']+)["\']',
    ]
    found: list[str] = []
    for pattern in patterns:
        found.extend(re.findall(pattern, page, flags=re.IGNORECASE))
    if "instagram.com" in url:
        found.extend(re.findall(r'"video_url":"([^"]+)"', page))
        found.extend(re.findall(r'"display_url":"([^"]+)"', page))
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in found:
        value = _json_unescape(item).replace("&amp;", "&")
        if value.startswith("//"):
            value = "https:" + value
        if not value.startswith(("http://", "https://")):
            continue
        if value in seen:
            continue
        seen.add(value)
        cleaned.append(value)
    return cleaned


async def _download_direct(session: aiohttp.ClientSession, url: str, path: Path) -> bool:
    try:
        async with session.get(url, allow_redirects=True) as response:
            if response.status != 200:
                return False
            size = 0
            with path.open("wb") as handle:
                async for chunk in response.content.iter_chunked(64 * 1024):
                    size += len(chunk)
                    if size > MAX_UPLOAD_SIZE:
                        handle.close()
                        path.unlink(missing_ok=True)
                        return False
                    handle.write(chunk)
            return path.exists() and path.stat().st_size > 0
    except Exception as exc:
        logger.debug("Direct media download failed: %s", exc)
        path.unlink(missing_ok=True)
        return False


async def _og_fallback(url: str, directory: str) -> list[Path]:
    headers = {"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"}
    timeout = aiohttp.ClientTimeout(total=45)
    files: list[Path] = []
    try:
        async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
            async with session.get(url, allow_redirects=True) as response:
                if response.status != 200:
                    return []
                content_type = (response.headers.get("content-type") or "").lower()
                if content_type.startswith("image/"):
                    suffix = ".jpg"
                    if "png" in content_type:
                        suffix = ".png"
                    elif "webp" in content_type:
                        suffix = ".webp"
                    path = Path(directory) / f"direct{suffix}"
                    if await _download_direct(session, str(response.url), path):
                        return [path]
                    return []
                if content_type.startswith("video/"):
                    path = Path(directory) / "direct.mp4"
                    if await _download_direct(session, str(response.url), path):
                        return [path]
                    return []
                page = await response.text(errors="ignore")
            candidates = _extract_meta_urls(page, url)
            if not candidates:
                return []
            for index, candidate in enumerate(candidates[:10], start=1):
                lower = candidate.lower().split("?")[0]
                suffix = Path(lower).suffix
                if suffix not in VIDEO_EXTENSIONS | IMAGE_EXTENSIONS:
                    suffix = ".jpg"
                path = Path(directory) / f"meta-{index}{suffix}"
                if await _download_direct(session, candidate, path):
                    files.append(path)
    except Exception as exc:
        logger.warning("OG fallback failed for %s: %s", url, exc)
    return files


async def download_media(url: str, directory: str) -> list[Path]:
    files = await asyncio.to_thread(_download_media_sync, url, directory)
    if files:
        return files
    return await _og_fallback(url, directory)


async def prepare_thumbnail(url: str | None, directory: str) -> Path | None:
    if not url:
        return None
    source = Path(directory) / "thumb-source"
    target = Path(directory) / "thumb.jpg"
    try:
        timeout = aiohttp.ClientTimeout(total=20)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            if not await _download_direct(session, url, source):
                return None
    except Exception:
        return None
    if not source.exists():
        return None
    for quality in ("5", "10"):
        try:
            _run_ffmpeg(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(source),
                    "-vf",
                    "scale=320:320:force_original_aspect_ratio=decrease,pad=320:320:(ow-iw)/2:(oh-ih)/2:color=black",
                    "-q:v",
                    quality,
                    str(target),
                ],
                timeout=60,
            )
        except Exception:
            continue
        if target.exists() and 0 < target.stat().st_size <= 200 * 1024:
            return target
    return None

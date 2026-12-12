from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import shutil
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Any

import aiohttp
from aiohttp import web
from cachetools import TTLCache

from bot.config import Config
from bot.constants import (
    AI_PRICE_UZS,
    AI_SUBSCRIPTION_DAYS,
    PAYMENT_CARD_LABEL,
    PAYMENT_CARD_NUMBER,
)
from bot.database import (
    add_favorite,
    get_favorites,
    get_playlist_tracks,
    get_playlists,
    get_setting,
    is_ai_active,
    record_ai_conversation,
)
from bot.services import downloader
from bot.services.ai_engine import parse_intent_heuristic, understand_query
from bot.services.music_search import search_music_intelligent
from bot.services.playlist_engine import create_ai_playlist
from bot.services.recommendation_engine import get_recommendations
from bot.utils import detect_platform

logger = logging.getLogger(__name__)

_TRACK_TOKENS: TTLCache[str, tuple[int, dict[str, Any]]] = TTLCache(maxsize=5000, ttl=3600)


def validate_init_data(init_data: str, bot_token: str) -> dict[str, Any] | None:
    if not init_data or not bot_token:
        return None
    pairs = urllib.parse.parse_qsl(init_data, keep_blank_values=True)
    values = dict(pairs)
    received_hash = values.get("hash") or ""
    if not received_hash:
        return None
    check_items: list[str] = []
    for key in sorted(values):
        if key == "hash":
            continue
        check_items.append(f"{key}={values[key]}")
    data_check_string = "\n".join(check_items)
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    computed = hmac.new(secret, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(computed, received_hash):
        return None
    try:
        auth_date = int(values.get("auth_date") or 0)
    except (TypeError, ValueError):
        return None
    now = int(time.time())
    if auth_date and (now - auth_date > 7 * 24 * 3600 or auth_date > now + 300):
        return None
    raw_user = values.get("user") or ""
    if not raw_user:
        return None
    try:
        user = json.loads(raw_user)
    except Exception:
        return None
    if not isinstance(user, dict) or not isinstance(user.get("id"), int):
        return None
    return user


def _user_id_from_request(request: web.Request, config: Config) -> int | None:
    init_data = request.headers.get("X-Init-Data") or request.query.get("initData") or ""
    user = validate_init_data(init_data, config.bot_token)
    if user is None:
        return None
    return int(user["id"])


def _issue_token(user_id: int, result: dict[str, Any], bot_token: str) -> str:
    seed = f"{user_id}:{result.get('id')}:{result.get('url')}:{result.get('direct_url')}:{bot_token}"
    token = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:24]
    _TRACK_TOKENS[token] = (int(user_id), dict(result))
    return token


def _public_result(user_id: int, result: dict[str, Any], bot_token: str) -> dict[str, Any]:
    return {
        "token": _issue_token(user_id, result, bot_token),
        "id": str(result.get("id") or ""),
        "title": str(result.get("title") or "Audio"),
        "performer": str(result.get("performer") or result.get("artist") or ""),
        "artist": str(result.get("artist") or result.get("performer") or ""),
        "duration": int(result.get("duration") or 0),
        "album": str(result.get("album") or ""),
        "source": str(result.get("source") or ""),
        "url": str(result.get("url") or result.get("webpage_url") or ""),
        "thumbnail": result.get("thumbnail"),
    }


def _error(status: int, message: str, code: str = "error") -> web.JSONResponse:
    return web.json_response({"ok": False, "error": code, "message": message}, status=status)


async def _cleanup_later(path: Path) -> None:
    await asyncio.sleep(180)
    shutil.rmtree(path, ignore_errors=True)


def _schedule_cleanup(path: Path) -> None:
    asyncio.create_task(_cleanup_later(path))


def _safe_filename(title: str, performer: str) -> str:
    raw = f"{performer} - {title}".strip(" -") or "melody"
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw).strip("._-")[:90]
    return f"{cleaned or 'melody'}.mp3"


async def _ensure_mp3(path: Path, workdir: Path) -> Path:
    if path.suffix.lower() == ".mp3":
        return path
    output = workdir / "clean.mp3"
    await asyncio.to_thread(downloader.extract_mp3, path, output)
    return output


async def _stream_direct_mp3(
    request: web.Request,
    url: str,
    result: dict[str, Any],
    clean_mp3: bool,
) -> web.StreamResponse | None:
    timeout = aiohttp.ClientTimeout(total=90)
    headers = {"User-Agent": downloader.USER_AGENT}
    session = aiohttp.ClientSession(timeout=timeout, headers=headers)
    try:
        upstream = await session.get(url, allow_redirects=True)
    except Exception as exc:
        await session.close()
        logger.warning("Direct MP3 stream connect failed, falling back: %s", exc)
        return None
    if upstream.status != 200:
        upstream.release()
        await session.close()
        logger.warning("Direct MP3 stream status=%s, falling back", upstream.status)
        return None
    response_headers = {"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"}
    if clean_mp3:
        filename = _safe_filename(
            str(result.get("title") or "melody"),
            str(result.get("performer") or result.get("artist") or ""),
        )
        response_headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    response = web.StreamResponse(status=200, headers=response_headers)
    response.content_type = "audio/mpeg"
    await response.prepare(request)
    try:
        async for chunk in upstream.content.iter_chunked(64 * 1024):
            await response.write(chunk)
    except Exception as exc:
        logger.debug("Direct MP3 stream interrupted: %s", exc)
    finally:
        upstream.close()
        await session.close()
    return response


async def _serve_track(request: web.Request, config: Config, clean_mp3: bool) -> web.StreamResponse:
    request_user_id = _user_id_from_request(request, config)
    token = request.match_info.get("token") or ""
    entry = _TRACK_TOKENS.get(token)
    if entry is None:
        return _error(404, "Trek eskirgan. Qaytadan qidiring.", "not_found")
    token_user_id, result = entry
    if int(token_user_id) != 0 and int(token_user_id) != int(request_user_id or 0):
        return _error(403, "Bu trek boshqa foydalanuvchiga tegishli.", "forbidden")
    direct_url = str(result.get("direct_url") or "")
    direct_source = str(result.get("source") or "")
    if direct_url and (direct_source == "hitmotop" or (direct_source == "audius" and not clean_mp3)):
        streamed = await _stream_direct_mp3(request, direct_url, result, clean_mp3)
        if streamed is not None:
            return streamed
    workdir = Path(tempfile.mkdtemp(prefix="melody-miniapp-"))
    try:
        path, info = await downloader.download_track(result, str(workdir))
        if clean_mp3 or path.suffix.lower() not in (".mp3", ".m4a", ".aac"):
            path = await _ensure_mp3(path, workdir)
    except Exception as exc:
        shutil.rmtree(workdir, ignore_errors=True)
        logger.warning("Mini App track serve failed: %s", exc)
        return _error(502, "Audio yuklab bo‘lmadi.", "download_failed")
    suffix = path.suffix.lower()
    content_type = "audio/mpeg" if suffix == ".mp3" else "audio/mp4" if suffix == ".m4a" else "audio/aac"
    headers = {"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"}
    if clean_mp3:
        filename = _safe_filename(
            str(info.get("title") or result.get("title") or "melody"),
            str(info.get("performer") or result.get("performer") or ""),
        )
        headers["Content-Disposition"] = f'attachment; filename="{filename}"'
        content_type = "audio/mpeg"
    response = web.FileResponse(path, headers=headers)
    response.content_type = content_type
    _schedule_cleanup(workdir)
    return response


async def _serve_clean_mp3_path(path: Path, workdir: Path, title: str, performer: str) -> web.StreamResponse:
    output = await _ensure_mp3(path, workdir)
    headers = {
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
        "Content-Disposition": f'attachment; filename="{_safe_filename(title, performer)}"',
    }
    response = web.FileResponse(output, headers=headers)
    response.content_type = "audio/mpeg"
    _schedule_cleanup(workdir)
    return response


def register_miniapp_routes(app: web.Application, config: Config) -> None:
    html_path = Path(__file__).with_name("miniapp.html")

    async def miniapp_page(_request: web.Request) -> web.StreamResponse:
        return web.FileResponse(
            html_path,
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Pragma": "no-cache",
            },
        )

    async def api_search(request: web.Request) -> web.JSONResponse:
        raw_user_id = _user_id_from_request(request, config)
        user_id = int(raw_user_id or 0)
        query = (request.query.get("q") or "").strip()[:300]
        if not query:
            return _error(400, "So‘rov bo‘sh.", "empty_query")
        use_ai = (request.query.get("ai") or "0") in ("1", "true", "yes")
        parsed = parse_intent_heuristic(query)
        if use_ai:
            if raw_user_id is None:
                return _error(401, "AI rejim uchun Telegram ichidan oching.", "unauthorized")
            active = int(raw_user_id) == config.admin_id or await is_ai_active(int(raw_user_id))
            ai_global = str(await get_setting("ai_enabled", "1") or "1") == "1"
            if not ai_global:
                return web.json_response({"ok": False, "error": "ai_off", "message": "AI vaqtincha o‘chirildi."}, status=403)
            if not active:
                return web.json_response(
                    {
                        "ok": False,
                        "error": "paywall",
                        "message": "AI rejim pulli.",
                        "price": AI_PRICE_UZS,
                        "days": AI_SUBSCRIPTION_DAYS,
                        "card": PAYMENT_CARD_NUMBER,
                        "card_label": PAYMENT_CARD_LABEL,
                    },
                    status=403,
                )
            results, used_intent = await search_music_intelligent(query, user_id=int(user_id), intent=parsed)
            intent_name = used_intent.intent
        else:
            results, background = await downloader.search_first_page(query, limit=20)
            has_direct = any(
                str(item.get("source") or "") in ("hitmotop", "audius") and item.get("direct_url")
                for item in results
            )
            if background is not None and not has_direct:
                try:
                    full_results = await asyncio.wait_for(background, timeout=10)
                    if full_results:
                        results = full_results
                except Exception as exc:
                    logger.debug("Mini App background search wait skipped: %s", exc)
            intent_name = parsed.intent
        public = [_public_result(int(user_id), item, config.bot_token) for item in results[:20]]
        return web.json_response({"ok": True, "intent": intent_name, "results": public})

    async def api_saved(request: web.Request) -> web.JSONResponse:
        user_id = _user_id_from_request(request, config)
        if user_id is None:
            return _error(401, "Telegram ichidan oching.", "unauthorized")
        favorites = await get_favorites(int(user_id), limit=20)
        favorite_items: list[dict[str, Any]] = []
        for favorite in favorites:
            result = dict(favorite.result_json or {})
            if not result.get("id"):
                result["id"] = favorite.track_key
            if not result.get("title"):
                result["title"] = favorite.title
            if not result.get("performer"):
                result["performer"] = favorite.performer
            favorite_items.append(_public_result(int(user_id), result, config.bot_token))
        playlists_out: list[dict[str, Any]] = []
        for playlist in await get_playlists(int(user_id), limit=10):
            tracks = await get_playlist_tracks(int(playlist.id))
            playlists_out.append(
                {
                    "id": int(playlist.id),
                    "title": playlist.title,
                    "mood": playlist.mood,
                    "tracks": [
                        _public_result(int(user_id), dict(track.result_json or {}), config.bot_token)
                        for track in tracks
                    ],
                }
            )
        return web.json_response({"ok": True, "favorites": favorite_items, "playlists": playlists_out})

    async def api_favorite(request: web.Request) -> web.JSONResponse:
        user_id = _user_id_from_request(request, config)
        if user_id is None:
            return _error(401, "Telegram ichidan oching.", "unauthorized")
        try:
            body = await request.json()
        except Exception:
            return _error(400, "JSON kutilmoqda.", "bad_request")
        token = str(body.get("token") or "")
        entry = _TRACK_TOKENS.get(token)
        if entry is None:
            return _error(404, "Trek eskirgan.", "not_found")
        token_user_id, result = entry
        if int(token_user_id) != int(user_id):
            return _error(403, "Ruxsat yo‘q.", "forbidden")
        favorite = await add_favorite(int(user_id), result)
        return web.json_response({"ok": True, "favorite_id": int(favorite.id)})

    async def api_ai_status(request: web.Request) -> web.JSONResponse:
        user_id = _user_id_from_request(request, config)
        if user_id is None:
            return _error(401, "Telegram ichidan oching.", "unauthorized")
        active = int(user_id) == config.admin_id or await is_ai_active(int(user_id))
        from bot.database import get_ai_until

        until = await get_ai_until(int(user_id))
        return web.json_response(
            {
                "ok": True,
                "is_admin": bool(int(user_id) == config.admin_id),
                "active": bool(active),
                "until": until.isoformat() if until is not None else None,
                "price": AI_PRICE_UZS,
                "days": AI_SUBSCRIPTION_DAYS,
                "card": PAYMENT_CARD_NUMBER,
                "card_label": PAYMENT_CARD_LABEL,
            }
        )

    async def api_chat(request: web.Request) -> web.JSONResponse:
        raw_user_id = _user_id_from_request(request, config)
        try:
            body = await request.json()
        except Exception:
            return _error(400, "JSON kutilmoqda.", "bad_request")
        mode = str(body.get("mode") or "simple").strip().lower()
        if mode not in ("simple", "music", "ai"):
            mode = "simple"
        if mode == "ai" and raw_user_id is None:
            return _error(401, "AI rejim uchun Telegram ichidan oching.", "unauthorized")
        user_id = int(raw_user_id or 0)
        text = str(body.get("text") or "").strip()[:1000]
        if not text:
            return _error(400, "Xabar bo‘sh.", "empty_text")

        reply = ""
        results: list[dict[str, Any]] = []
        intent_name = "search"
        try:
            if mode == "ai":
                ai_global = str(await get_setting("ai_enabled", "1") or "1") == "1"
                if not ai_global:
                    return web.json_response(
                        {"ok": False, "error": "ai_off", "message": "AI rejim vaqtincha o‘chirildi."},
                        status=403,
                    )
                active = int(user_id) == config.admin_id or await is_ai_active(int(user_id))
                if not active:
                    return web.json_response(
                        {
                            "ok": False,
                            "error": "paywall",
                            "message": "AI rejim pulli.",
                            "price": AI_PRICE_UZS,
                            "days": AI_SUBSCRIPTION_DAYS,
                            "card": PAYMENT_CARD_NUMBER,
                            "card_label": PAYMENT_CARD_LABEL,
                        },
                        status=403,
                    )
                understood = await understand_query(text, user_id=int(user_id))
                intent_name = understood.intent
                if understood.intent == "playlist":
                    playlist, tracks, _parsed = await create_ai_playlist(
                        text,
                        user_id=int(user_id),
                        intent=understood,
                    )
                    results = [dict(track.result_json or {}) for track in tracks]
                    reply = f"📀 {playlist.title} tayyor — {len(results)} ta trek."
                elif understood.intent in ("recommend", "similar"):
                    results, _parsed = await get_recommendations(
                        text,
                        user_id=int(user_id),
                        intent=understood,
                    )
                    reply = "✨ Sizga mos tavsiyalar:"
                else:
                    results, _parsed = await search_music_intelligent(
                        text,
                        user_id=int(user_id),
                        intent=understood,
                    )
                    reply = "🎵 Topilgan musiqalar:" if results else "❌ Hech narsa topilmadi."
            elif mode == "music":
                parsed = parse_intent_heuristic(text)
                intent_name = parsed.intent
                results, _bg = await downloader.search_first_page(text, limit=20)
                reply = f"🎵 {len(results)} ta natija topildi." if results else "❌ Hech narsa topilmadi. Boshqacha nom yozing."
            else:
                lower = text.lower()
                parsed = parse_intent_heuristic(text)
                intent_name = parsed.intent
                if any(word in lower for word in ("salom", "hello", "привет", "hi")) and len(text) < 40:
                    reply = "👋 Salom! Musiqa topish uchun qo‘shiq nomini yozing, havola yuboring yoki fayl tashlang."
                elif any(word in lower for word in ("yordam", "help", "qanday")):
                    reply = (
                        "Yordam: qo‘shiq nomi yozsangiz topaman. Havola yuborsangiz MP3 qilaman. "
                        "Fayl tashlasangiz toza MP3 formatda qaytaraman. AI chat pulli rejimda kuchliroq qidiradi."
                    )
                elif any(word in lower for word in ("rahmat", "tashakkur", "спасибо")):
                    reply = "Arzimaydi! Yana musiqa kerak bo‘lsa yozing 🎵"
                else:
                    results, _bg = await downloader.search_first_page(text, limit=20)
                    reply = f"🎵 {len(results)} ta natija topildi." if results else "❌ Topilmadi. Qo‘shiq nomi yoki ijrochini aniqroq yozing."
        except Exception as exc:
            logger.exception("Mini App chat failed: %s", exc)
            return _error(502, "Chatda xatolik yuz berdi.", "chat_failed")

        if raw_user_id is not None:
            try:
                await record_ai_conversation(int(user_id), "user", text)
                await record_ai_conversation(int(user_id), "assistant", reply[:500])
            except Exception as exc:
                logger.debug("Chat history record failed: %s", exc)
        public = [_public_result(int(user_id), item, config.bot_token) for item in results[:20]]
        return web.json_response({"ok": True, "reply": reply, "intent": intent_name, "mode": mode, "results": public})

    async def api_play(request: web.Request) -> web.StreamResponse:
        return await _serve_track(request, config, clean_mp3=False)

    async def api_download(request: web.Request) -> web.StreamResponse:
        return await _serve_track(request, config, clean_mp3=True)

    async def api_mp3_link(request: web.Request) -> web.StreamResponse:
        _raw_user_id = _user_id_from_request(request, config)
        try:
            body = await request.json()
        except Exception:
            return _error(400, "JSON kutilmoqda.", "bad_request")
        url = str(body.get("url") or "").strip()
        platform = detect_platform(url)
        if not url or platform is None:
            return _error(400, "Qo‘llab-quvvatlanadigan havola yuboring.", "bad_url")
        workdir = Path(tempfile.mkdtemp(prefix="melody-miniapp-mp3-"))
        try:
            if platform == "youtube":
                path, info = await downloader.download_audio(url, str(workdir))
                title = str(info.get("title") or "melody")
                performer = str(info.get("uploader") or "")
            else:
                files = await downloader.download_media(url, str(workdir))
                if not files:
                    shutil.rmtree(workdir, ignore_errors=True)
                    return _error(502, "Media yuklab bo‘lmadi.", "download_failed")
                path = files[0]
                title = path.stem
                performer = ""
            return await _serve_clean_mp3_path(path, workdir, title, performer)
        except Exception as exc:
            shutil.rmtree(workdir, ignore_errors=True)
            logger.warning("Mini App MP3 link failed: %s", exc)
            return _error(502, "MP3 tayyorlab bo‘lmadi.", "download_failed")

    async def api_mp3_upload(request: web.Request) -> web.StreamResponse:
        _raw_user_id = _user_id_from_request(request, config)
        try:
            reader = await request.multipart()
            part = await reader.next()
            if part is None or part.name != "file":
                return _error(400, "Fayl yuborilmadi.", "bad_request")
            data = await part.read()
        except Exception as exc:
            logger.debug("Mini App upload read failed: %s", exc)
            return _error(400, "Faylni o‘qib bo‘lmadi.", "bad_request")
        if not data or len(data) > 25 * 1024 * 1024:
            return _error(400, "Fayl 25 MB dan katta bo‘lmasligi kerak.", "too_large")
        workdir = Path(tempfile.mkdtemp(prefix="melody-miniapp-upload-"))
        try:
            suffix = Path(part.filename or "audio.mp3").suffix.lower() or ".mp3"
            if suffix not in (".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".mp4", ".webm", ".bin"):
                suffix = ".bin"
            source = workdir / f"input{suffix}"
            source.write_bytes(data)
            stem = Path(part.filename or "melody").stem or "melody"
            return await _serve_clean_mp3_path(source, workdir, stem, "")
        except Exception as exc:
            shutil.rmtree(workdir, ignore_errors=True)
            logger.warning("Mini App MP3 upload failed: %s", exc)
            return _error(502, "MP3 tayyorlab bo‘lmadi.", "download_failed")

    app.router.add_get("/app", miniapp_page)
    app.router.add_get("/api/search", api_search)
    app.router.add_get("/api/saved", api_saved)
    app.router.add_post("/api/favorite", api_favorite)
    app.router.add_get("/api/ai-status", api_ai_status)
    app.router.add_post("/api/chat", api_chat)
    app.router.add_get("/api/play/{token}", api_play)
    app.router.add_get("/api/download/{token}", api_download)
    app.router.add_post("/api/mp3-link", api_mp3_link)
    app.router.add_post("/api/mp3-upload", api_mp3_upload)

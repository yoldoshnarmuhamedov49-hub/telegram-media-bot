from __future__ import annotations

import re
from typing import Any

try:
    from rapidfuzz import fuzz as _rf_fuzz
except Exception:  # pragma: no cover
    _rf_fuzz = None  # type: ignore[assignment]

from bot.services.ai_engine import AIIntent, transliterate_cyrillic

_SOURCE_BONUS = {
    "hitmotop": 12.0,
    "youtube": 11.0,
    "soundcloud": 10.0,
    "deezer": 3.0,
    "audius": 9.0,
    "musicbrainz": 5.0,
    "itunes": 5.0,
}


def normalize_match_text(text: str) -> str:
    latin = transliterate_cyrillic(str(text or "")).lower()
    latin = re.sub(r"[^a-z0-9 ]+", " ", latin)
    return " ".join(latin.split())


def result_identity(result: dict[str, Any]) -> str:
    title = normalize_match_text(str(result.get("title") or ""))
    performer = normalize_match_text(str(result.get("performer") or result.get("artist") or ""))
    if title:
        return f"{title}|{performer}"
    return str(result.get("id") or "")


def dedupe_results(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for result in results:
        key = result_identity(result)
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(result)
    return unique


def _similarity(query: str, candidate: str) -> float:
    if not query or not candidate:
        return 0.0
    if _rf_fuzz is not None:
        return float(_rf_fuzz.ratio(query, candidate)) * 0.55 + float(
            _rf_fuzz.token_set_ratio(query, candidate)
        ) * 0.45
    query_tokens = set(query.split())
    candidate_tokens = set(candidate.split())
    if not query_tokens:
        return 0.0
    return 100.0 * len(query_tokens & candidate_tokens) / max(1, len(query_tokens | candidate_tokens))


def score_result(query: str, intent: AIIntent | None, result: dict[str, Any]) -> float:
    query_norm = normalize_match_text(query)
    title_norm = normalize_match_text(str(result.get("title") or ""))
    performer_norm = normalize_match_text(str(result.get("performer") or result.get("artist") or ""))
    haystack = f"{title_norm} {performer_norm}".strip()
    score = _SOURCE_BONUS.get(str(result.get("source") or ""), 0.0)
    score += _similarity(query_norm, haystack) * 0.7
    if intent is not None:
        artist_norm = normalize_match_text(intent.artist)
        title_query_norm = normalize_match_text(intent.title)
        if artist_norm and (artist_norm in performer_norm or artist_norm in title_norm):
            score += 35.0
        if title_query_norm and title_query_norm == title_norm:
            score += 45.0
        elif title_query_norm and title_query_norm in title_norm:
            score += 25.0
        if intent.genre and intent.genre.lower() in haystack:
            score += 8.0
        if intent.mood and intent.mood.lower() in haystack:
            score += 6.0
        if not intent.artist:
            query_tokens = query_norm.split()
            for split_at in range(1, min(3, len(query_tokens))):
                artist_part = " ".join(query_tokens[:split_at])
                title_part = " ".join(query_tokens[split_at:])
                if title_part and artist_part in haystack and title_part in title_norm:
                    score += 35.0
                    break
    try:
        duration = int(result.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0
    if 45 <= duration <= 420:
        score += 8.0
    elif duration == 0:
        score += 1.0
    elif duration > 900:
        score -= 8.0
    return score


def rank_results(
    query: str,
    intent: AIIntent | None,
    results: list[dict[str, Any]],
    limit: int = 50,
) -> list[dict[str, Any]]:
    unique = dedupe_results(results)
    scored: list[tuple[float, int, dict[str, Any]]] = []
    for index, result in enumerate(unique):
        scored.append((score_result(query, intent, result), -index, result))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    ranked: list[dict[str, Any]] = []
    for _score, _neg_index, result in scored[: max(1, int(limit))]:
        ranked.append(dict(result))
    return ranked

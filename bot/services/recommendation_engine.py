from __future__ import annotations

import logging
from typing import Any

from bot.services import downloader
from bot.services.ai_engine import AIIntent, understand_query
from bot.services.music_search import search_music_intelligent
from bot.services.search_ranker import dedupe_results, rank_results

logger = logging.getLogger(__name__)


async def get_recommendations(
    text: str,
    *,
    user_id: int | None = None,
    intent: AIIntent | None = None,
) -> tuple[list[dict[str, Any]], AIIntent]:
    parsed = intent or await understand_query(text, user_id=user_id)
    if user_id is not None and not parsed.intent == "search":
        try:
            from bot.database import get_favorites, get_user_preference

            preference = await get_user_preference(user_id)
            if not parsed.genre and preference.get("genres"):
                parsed.genre = str(preference["genres"][0])
            if not parsed.mood and preference.get("moods"):
                parsed.mood = str(preference["moods"][0])
            favorites = await get_favorites(user_id, limit=5)
            _ = favorites
        except Exception as exc:
            logger.debug("Preference load failed: %s", exc)

    results, parsed = await search_music_intelligent(text, user_id=user_id, intent=parsed)
    collected: list[dict[str, Any]] = list(results)

    seed_performers: list[str] = []
    for item in results[:10]:
        performer = str(item.get("performer") or item.get("artist") or "").strip()
        if performer and performer.lower() != parsed.artist.lower() and performer not in seed_performers:
            seed_performers.append(performer)
    for performer in seed_performers[:2]:
        try:
            related = await downloader.search_music(performer, limit=20)
            collected.extend(related)
        except Exception as exc:
            logger.debug("Related performer search failed: %s", exc)

    ranked = rank_results(text, parsed, dedupe_results(collected), limit=max(10, int(parsed.count or 10)))
    return ranked, parsed

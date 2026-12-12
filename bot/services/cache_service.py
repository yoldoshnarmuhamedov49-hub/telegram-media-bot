from __future__ import annotations

from typing import Any

from bot.database import cleanup_caches
from bot.services import downloader


async def clear_all_caches() -> dict[str, Any]:
    downloader.clear_search_cache()
    db_counts = await cleanup_caches()
    return {"search_cache": "cleared", **db_counts}

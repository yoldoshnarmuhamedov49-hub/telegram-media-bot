from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from bot.services import downloader, music_search


def fake_results(query: str) -> list[dict]:
    return [
        {
            "id": f"hm:{query}:1",
            "title": f"{query} Hit",
            "performer": "Test Artist",
            "artist": "Test Artist",
            "duration": 180,
            "url": "https://example.com/track.mp3",
            "webpage_url": "https://example.com/track.mp3",
            "direct_url": "https://example.com/track.mp3",
            "thumbnail": None,
            "source": "hitmotop",
        },
        {
            "id": f"hm:{query}:2",
            "title": f"{query} Hit",
            "performer": "Test Artist",
            "artist": "Test Artist",
            "duration": 180,
            "url": "https://example.com/track.mp3",
            "webpage_url": "https://example.com/track.mp3",
            "direct_url": "https://example.com/track.mp3",
            "thumbnail": None,
            "source": "deezer",
        },
    ]


class TestIntelligentSearch(unittest.IsolatedAsyncioTestCase):
    async def test_mocked_search_dedupes(self) -> None:
        async def fake_first_page(query: str, limit: int = 50) -> tuple[list[dict], None]:
            return fake_results(query), None

        with patch.object(downloader, "search_first_page", side_effect=fake_first_page), patch.object(
            music_search, "_metadata_results", new=AsyncMock(return_value=[])
        ):
            results, intent = await music_search.search_music_intelligent("funk")
        self.assertEqual(intent.intent, "search")
        self.assertEqual(len(results), 1)

    async def test_empty_query_returns_empty(self) -> None:
        results, _intent = await music_search.search_music_intelligent("   ")
        self.assertEqual(results, [])


if __name__ == "__main__":
    unittest.main()

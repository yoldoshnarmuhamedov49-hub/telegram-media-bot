from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from bot.services.ai_engine import parse_intent_heuristic, transliterate_cyrillic
from bot.services.ai_providers import AIConfig, analyze_with_provider, get_provider
from bot.services.search_ranker import dedupe_results, rank_results


class TestAIIntent(unittest.IsolatedAsyncioTestCase):
    def test_transliteration(self) -> None:
        self.assertEqual(transliterate_cyrillic("русская"), "russkaya")
        self.assertEqual(transliterate_cyrillic("ўзбек"), "o'zbek")

    def test_uzbek_recommendation_intent(self) -> None:
        intent = parse_intent_heuristic("Menga yangi o'zbek qo'shiqlarini top")
        self.assertEqual(intent.language_filter, "uz")
        self.assertIn(intent.intent, ("search", "recommend"))

    def test_playlist_intent(self) -> None:
        intent = parse_intent_heuristic("Romantik playlist yarat")
        self.assertEqual(intent.intent, "playlist")
        self.assertEqual(intent.mood, "romantic")

    def test_similar_intent_and_count(self) -> None:
        intent = parse_intent_heuristic("Shunga o'xshagan yana 10 ta qo'shiq top")
        self.assertEqual(intent.intent, "similar")
        self.assertEqual(intent.count, 10)

    def test_decade_detection(self) -> None:
        intent = parse_intent_heuristic("2000-yillardagi rus musiqalarini tavsiya qil")
        self.assertEqual(intent.decade, "2000s")
        self.assertEqual(intent.language_filter, "ru")

    def test_spelling_expansion(self) -> None:
        intent = parse_intent_heuristic("montaggem")
        self.assertTrue(any("montagem" in query.lower() for query in intent.queries))

    async def test_missing_provider_uses_fallback(self) -> None:
        env = {"AI_PROVIDER": "", "AI_API_KEY": "", "AI_MODEL": "", "AI_ENABLED": "true"}
        with patch.dict(os.environ, env, clear=False):
            data, provider, _model, attempted = await analyze_with_provider("funk")
        self.assertIsNone(data)
        self.assertFalse(attempted)
        self.assertEqual(provider, "")

    def test_provider_none_when_disabled(self) -> None:
        config = AIConfig(provider="openai", api_key="x", model="m", enabled=False)
        self.assertIsNone(get_provider(config))

    def test_sevara_split_ranking(self) -> None:
        results = [
            {"id": "x", "title": "Seni", "performer": "Other Singer", "duration": 200, "source": "youtube"},
            {"id": "y", "title": "Seni", "performer": "Sevara Nazar", "duration": 210, "source": "hitmotop"},
        ]
        intent = parse_intent_heuristic("Sevara Nazar seni")
        ranked = rank_results("Sevara Nazar seni", intent, results, limit=10)
        self.assertEqual(ranked[0]["performer"], "Sevara Nazar")

    def test_unidecode_normalization(self) -> None:
        self.assertEqual(transliterate_cyrillic("Beyoncé"), "Beyonce")

    def test_ranker_dedupe_and_exact_match(self) -> None:
        results = [
            {"id": "a", "title": "Other Song", "performer": "Singer", "duration": 200, "source": "youtube"},
            {"id": "b", "title": "Party Funk", "performer": "DJ Test", "duration": 180, "source": "hitmotop"},
            {"id": "c", "title": "Party Funk", "performer": "DJ Test", "duration": 180, "source": "deezer"},
        ]
        self.assertEqual(len(dedupe_results(results)), 2)
        intent = parse_intent_heuristic("Party Funk DJ Test")
        ranked = rank_results("Party Funk DJ Test", intent, results, limit=10)
        self.assertEqual(ranked[0]["title"], "Party Funk")


if __name__ == "__main__":
    unittest.main()

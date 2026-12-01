import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.schemas.context import UserPreferenceProfile
from app.workers.response_worker import _build_quick_replies
from app.workers.retrieval_worker import _personalize_rerank
from app.workers.rewrite_worker import _extract_explicit_traits, _parse_rewrite_output


class TestPhase3Personalization(unittest.TestCase):
    def test_rerank_promotes_preferred_length_and_demotes_avoided(self):
        prefs = UserPreferenceProfile(
            preferred_categories=["Chân váy"],
            preferred_lengths=["ngan"],
            preferred_styles=["nang_dong"],
            avoided_traits={"lengths": ["dai"]},
            confidence_level="high",
            missing_dimensions=[],
        )
        hits = [
            {
                "id": "long-1",
                "score": 0.72,
                "payload": {
                    "product_id": "L1",
                    "product_name": "Chân váy dài maxi",
                    "category_name": "Chân váy",
                    "length": "dai",
                    "styles": ["nu_tinh"],
                },
            },
            {
                "id": "short-1",
                "score": 0.65,
                "payload": {
                    "product_id": "S1",
                    "product_name": "Chân váy ngắn chữ A",
                    "category_name": "Chân váy",
                    "length": "ngan",
                    "styles": ["nang_dong"],
                },
            },
        ]

        ranked = _personalize_rerank(hits, prefs, {}, "new_search")
        self.assertEqual(ranked[0]["id"], "short-1")
        self.assertGreater(ranked[0]["score"], ranked[1]["score"])

    def test_rerank_respects_explicit_override(self):
        prefs = UserPreferenceProfile(
            preferred_lengths=["ngan"],
            avoided_traits={"lengths": ["dai"]},
            confidence_level="high",
        )
        explicit = _extract_explicit_traits("lần này tìm giúp mình váy dài đi tiệc")
        self.assertEqual(explicit.get("lengths"), ["dai"])

        hits = [
            {
                "id": "long-1",
                "score": 0.75,
                "payload": {"product_id": "L1", "length": "dai"},
            },
            {
                "id": "short-1",
                "score": 0.65,
                "payload": {"product_id": "S1", "length": "ngan"},
            },
        ]
        ranked = _personalize_rerank(hits, prefs, explicit, "new_search")
        self.assertEqual(ranked[0]["id"], "long-1")

    def test_quick_replies_for_cold_start_and_personalized(self):
        cold_prefs = UserPreferenceProfile(
            confidence_level="empty",
            missing_dimensions=["occasion", "style", "fit_length"],
        )
        chips = _build_quick_replies(cold_prefs, is_vague_query=True, conversation_intent="new_search")
        self.assertTrue(2 <= len(chips) <= 4)

        high_prefs = UserPreferenceProfile(confidence_level="high", missing_dimensions=[])
        self.assertEqual(_build_quick_replies(high_prefs, False, "new_search"), [])
        self.assertEqual(_build_quick_replies(cold_prefs, True, "compare"), [])

    def test_parse_rewrite_output_with_is_vague(self):
        raw = '{"intent": "new_search", "is_vague": true, "active_products": [], "queries": ["váy đi chơi", "set đồ nữ"]}'
        intent, is_vague, active, queries = _parse_rewrite_output(raw, "tư vấn đồ", 3)
        self.assertEqual(intent, "new_search")
        self.assertTrue(is_vague)
        self.assertEqual(active, [])
        self.assertEqual(queries, ["váy đi chơi", "set đồ nữ"])


if __name__ == "__main__":
    unittest.main()

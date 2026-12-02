import asyncio
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.schemas.chat import ChatRequest
from app.schemas.context import PipelineContext, RetrievedItem, UserPreferenceProfile
from app.services.chat_pipeline import ChatPipeline
from app.workers.response_worker import ResponseWorker
from app.workers.retrieval_worker import RetrievalWorker, _matches_category, _personalize_rerank
from app.workers.rewrite_worker import (
    RewriteWorker,
    _extract_recent_category_from_history,
    _extract_shown_products_from_history,
    _parse_rewrite_output,
    extract_all_categories,
)


class _StubLLMClient:
    def __init__(self, reply: str | None = None, configured: bool = True) -> None:
        self._reply = reply
        self._configured = configured
        self.last_messages = None
        self.last_system_prompt = None

    def is_configured(self) -> bool:
        return self._configured

    async def generate(self, **kwargs) -> str | None:
        self.last_messages = kwargs.get("messages")
        self.last_system_prompt = kwargs.get("system_prompt")
        return self._reply


class _StubEmbeddingClient:
    async def embed_batch(self, texts: list[str], task: str = "retrieval.query") -> list[list[float]]:
        return [[0.1, 0.2, 0.3] for _ in texts]


class _StubQdrantClient:
    def __init__(self, hits: list[dict]) -> None:
        self._hits = hits
        self.last_limit = 0

    def search(self, query_vector: list[float], limit: int = 5, score_threshold=None) -> list[dict]:
        self.last_limit = limit
        return list(self._hits[:limit])


def _run_coro(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class TestConversationContinuity(unittest.TestCase):
    def test_extract_categories_no_overlap(self):
        self.assertEqual(
            extract_all_categories("Bạn thích mặc set đồ, quần hay áo?"),
            [("set_bo", "Set bộ"), ("quan_dai", "Quần"), ("ao", "Áo")],
        )
        self.assertEqual(
            extract_all_categories("Bạn muốn xem chi tiết mẫu áo khoác nào không ạ? 🧥"),
            [("ao_khoac", "Áo khoác")],
        )
        self.assertEqual(
            extract_all_categories("ÁO BLAZER CÔNG SỞ K04"),
            [("ao_khoac", "Áo khoác")],
        )
        self.assertEqual(
            extract_all_categories("SET ÁO KHOÁC VÁY THIẾT KẾ")[0],
            ("set_bo", "Set bộ"),
        )

    def test_screenshot_case_alternative_keeps_jacket_category_and_excludes_shown(self):
        history = [
            {"role": "user", "text": "Mình muốn tìm áo khoác đi làm"},
            {
                "role": "assistant",
                "text": (
                    "Selene gợi ý bạn một số mẫu áo khoác phù hợp:\n"
                    "1. **ÁO KHOÁC TWEED K01**: Dáng ngắn sang trọng, màu kem.\n"
                    "2. **ÁO KHOÁC BLAZER K02**: Phom suông công sở màu đen.\n"
                    "Bạn muốn xem chi tiết mẫu áo khoác nào không ạ? 🧥"
                ),
            },
        ]
        ctx = PipelineContext(
            original_message="Tư vấn mẫu khác nhé",
            history=history,
        )
        worker = RewriteWorker(_StubLLMClient(configured=False))
        out = _run_coro(worker.run(ctx))

        self.assertEqual(out.conversation_intent, "alternative")
        self.assertEqual(out.active_category, "ao_khoac")
        self.assertEqual(out.active_category_label, "Áo khoác")
        self.assertIn("ÁO KHOÁC TWEED K01", out.excluded_product_names)
        self.assertIn("ÁO KHOÁC BLAZER K02", out.excluded_product_names)
        self.assertTrue(any("áo khoác" in q.casefold() for q in out.rewritten_queries))

    def test_screenshot_case_minimal_outro_history_keeps_jacket_category(self):
        history = [
            {"role": "assistant", "text": "Bạn muốn xem chi tiết mẫu áo khoác nào không ạ? 🧥"},
        ]
        ctx = PipelineContext(original_message="Tư vấn mẫu khác nhé", history=history)
        worker = RewriteWorker(_StubLLMClient(configured=False))
        out = _run_coro(worker.run(ctx))

        self.assertEqual(out.conversation_intent, "alternative")
        self.assertEqual(out.active_category, "ao_khoac")
        self.assertTrue(any("áo khoác" in q.casefold() for q in out.rewritten_queries))

    def test_short_attribute_reply_inherits_active_category(self):
        history = [
            {"role": "user", "text": "Cho mình xem áo khoác"},
            {"role": "assistant", "text": "Bạn dự định mặc áo khoác đi làm hay đi chơi ạ?"},
        ]
        ctx = PipelineContext(original_message="Đi làm / Công sở", history=history)
        worker = RewriteWorker(_StubLLMClient(configured=False))
        out = _run_coro(worker.run(ctx))

        self.assertEqual(out.conversation_intent, "new_search")
        self.assertEqual(out.active_category, "ao_khoac")
        self.assertIn("Áo khoác Đi làm / Công sở", out.rewritten_queries)

    def test_affirmative_reply_to_pairing_offer_switches_to_offered_category(self):
        history = [
            {
                "role": "assistant",
                "text": (
                    "Với 52kg bạn mặc **CHÂN VÁY MIDI Z04612** size 4 rất vừa nhé! "
                    "Bạn có muốn mình gợi ý thêm áo phối cùng không?"
                ),
            }
        ]
        ctx = PipelineContext(original_message="Có, gợi ý giúp mình", history=history)
        worker = RewriteWorker(_StubLLMClient(configured=False))
        out = _run_coro(worker.run(ctx))

        self.assertEqual(out.active_category, "ao")
        self.assertTrue(any("áo phối cùng" in q.casefold() for q in out.rewritten_queries))

    def test_explicit_category_switch_overrides_previous_category(self):
        history = [
            {"role": "assistant", "text": "Bạn muốn xem chi tiết mẫu áo khoác nào không ạ? 🧥"},
        ]
        ctx = PipelineContext(original_message="Cho mình xem set bộ đi chơi nhé", history=history)
        worker = RewriteWorker(_StubLLMClient(configured=False))
        out = _run_coro(worker.run(ctx))

        self.assertEqual(out.conversation_intent, "new_search")
        self.assertEqual(out.active_category, "set_bo")
        self.assertEqual(out.excluded_product_names, [])

    def test_ordinal_followup_targets_exact_product(self):
        history = [
            {
                "role": "assistant",
                "text": (
                    "Selene gợi ý bạn:\n"
                    "1. **ÁO KHOÁC TWEED K01**: Dáng ngắn.\n"
                    "2. **ÁO KHOÁC BLAZER K02**: Phom suông.\n"
                    "Bạn muốn xem chi tiết mẫu áo khoác nào không ạ?"
                ),
            }
        ]
        ctx = PipelineContext(original_message="Tư vấn kỹ hơn mẫu thứ 2", history=history)
        worker = RewriteWorker(_StubLLMClient(configured=False))
        out = _run_coro(worker.run(ctx))

        self.assertEqual(out.conversation_intent, "followup")
        self.assertEqual(out.active_product_names, ["ÁO KHOÁC BLAZER K02"])

    def test_retrieval_alternative_returns_only_unseen_same_category(self):
        qdrant_hits = [
            {
                "id": "1",
                "score": 0.92,
                "payload": {
                    "product_id": "K01",
                    "product_name": "ÁO KHOÁC TWEED K01",
                    "category_name": "Áo khoác",
                    "product_type": "ao_khoac",
                },
            },
            {
                "id": "2",
                "score": 0.89,
                "payload": {
                    "product_id": "S01",
                    "product_name": "SET BỘ THIẾT KẾ S01",
                    "category_name": "Set bộ",
                    "product_type": "set_bo",
                },
            },
            {
                "id": "3",
                "score": 0.85,
                "payload": {
                    "product_id": "K03",
                    "product_name": "ÁO KHOÁC MĂNG TÔ K03",
                    "category_name": "Áo khoác",
                    "product_type": "ao_khoac",
                },
            },
            {
                "id": "4",
                "score": 0.80,
                "payload": {
                    "product_id": "K04",
                    "product_name": "ÁO BLAZER CÔNG SỞ K04",
                    "category_name": "Áo khoác",
                    "product_type": "ao",  # even if sync tagged 'ao', name has BLAZER
                },
            },
        ]
        worker = RetrievalWorker(_StubEmbeddingClient(), _StubQdrantClient(qdrant_hits))
        worker._product_supabase = None
        ctx = PipelineContext(
            original_message="Tư vấn mẫu khác nhé",
            rewritten_query="Áo khoác nữ thiết kế",
            rewritten_queries=["Áo khoác nữ thiết kế"],
            conversation_intent="alternative",
            active_category="ao_khoac",
            active_category_label="Áo khoác",
            excluded_product_names=["ÁO KHOÁC TWEED K01"],
            user_preferences=UserPreferenceProfile(
                preferred_categories=["Set bộ"],
                confidence_level="high",
            ),
        )
        out = _run_coro(worker.run(ctx))

        self.assertFalse(out.category_exhausted)
        returned_ids = [item.product_id for item in out.retrieved_items]
        self.assertEqual(returned_ids, ["K03", "K04"])
        self.assertNotIn("K01", returned_ids)
        self.assertNotIn("S01", returned_ids)

    def test_retrieval_marks_category_exhausted_instead_of_returning_unrelated_sets(self):
        qdrant_hits = [
            {
                "id": "1",
                "score": 0.92,
                "payload": {
                    "product_id": "K01",
                    "product_name": "ÁO KHOÁC TWEED K01",
                    "category_name": "Áo khoác",
                    "product_type": "ao_khoac",
                },
            },
            {
                "id": "2",
                "score": 0.88,
                "payload": {
                    "product_id": "S01",
                    "product_name": "SET BỘ THIẾT KẾ S01",
                    "category_name": "Set bộ",
                    "product_type": "set_bo",
                },
            },
        ]
        worker = RetrievalWorker(_StubEmbeddingClient(), _StubQdrantClient(qdrant_hits))
        worker._product_supabase = None
        ctx = PipelineContext(
            original_message="Tư vấn mẫu khác nhé",
            rewritten_query="Áo khoác nữ thiết kế",
            rewritten_queries=["Áo khoác nữ thiết kế"],
            conversation_intent="alternative",
            active_category="ao_khoac",
            active_category_label="Áo khoác",
            excluded_product_names=["ÁO KHOÁC TWEED K01"],
        )
        out = _run_coro(worker.run(ctx))

        self.assertTrue(out.category_exhausted)
        self.assertEqual(out.retrieved_items, [])

    def test_personalize_rerank_does_not_hijack_active_category(self):
        prefs = UserPreferenceProfile(
            preferred_categories=["Set bộ"],
            confidence_level="high",
        )
        hits = [
            {
                "id": "s1",
                "score": 0.72,
                "payload": {"product_name": "SET BỘ THIẾT KẾ", "category_name": "Set bộ", "product_type": "set_bo"},
            },
            {
                "id": "k1",
                "score": 0.65,
                "payload": {"product_name": "ÁO KHOÁC TWEED", "category_name": "Áo khoác", "product_type": "ao_khoac"},
            },
        ]
        ranked = _personalize_rerank(hits, prefs, {}, "alternative", active_category="ao_khoac")
        self.assertEqual(ranked[0]["id"], "k1")

    def test_response_worker_passes_continuity_metadata_and_exhausted_fallback(self):
        ctx = PipelineContext(
            original_message="Tư vấn mẫu khác nhé",
            conversation_intent="alternative",
            active_category="ao_khoac",
            active_category_label="Áo khoác",
            excluded_product_names=["ÁO KHOÁC TWEED K01"],
            category_exhausted=True,
            retrieved_items=[],
        )
        stub = _StubLLMClient(
            reply=(
                "Hiện tại Selene đã giới thiệu hết các mẫu áo khoác đang có rồi ạ. "
                "Bạn muốn xem thử sang set bộ, váy đầm hay áo sơ mi không ạ?\n"
                '<<QUICK_REPLIES>>["Set bộ", "Váy / Đầm", "Áo sơ mi"]<</QUICK_REPLIES>>'
            )
        )
        worker = ResponseWorker(stub)
        out = _run_coro(worker.run(ctx))

        self.assertIn("áo khoác", out.reply.casefold())
        self.assertEqual(out.quick_replies, ["Set bộ", "Váy / Đầm", "Áo sơ mi"])
        payload = json.loads(stub.last_messages[-1]["content"])
        self.assertEqual(payload["active_category"], "Áo khoác")
        self.assertTrue(payload["category_exhausted"])
        self.assertEqual(payload["excluded_products"], ["ÁO KHOÁC TWEED K01"])
        self.assertIn("KHÔNG còn thêm mẫu áo khoác", stub.last_system_prompt)

    def test_response_worker_unconfigured_fallback_when_category_exhausted(self):
        ctx = PipelineContext(
            original_message="Tư vấn mẫu khác nhé",
            conversation_intent="alternative",
            active_category="ao_khoac",
            active_category_label="Áo khoác",
            category_exhausted=True,
            retrieved_items=[],
        )
        worker = ResponseWorker(_StubLLMClient(configured=False))
        out = _run_coro(worker.run(ctx))

        self.assertIn("áo khoác", out.reply.casefold())
        self.assertEqual(out.quick_replies, ["Set đồ", "Váy / Đầm", "Áo sơ mi"])

    def test_chitchat_heuristic_detection(self):
        worker = RewriteWorker(_StubLLMClient(configured=False))
        chitchat_messages = [
            "Chào shop",
            "Cảm ơn shop nhiều nhé",
            "Không cần đâu",
            "Không, cảm ơn nhé",
            "Thôi không cần tư vấn nữa",
            "Để mình suy nghĩ thêm đã",
            "Ok bạn",
            "Dạ vâng",
            "😊",
        ]
        for msg in chitchat_messages:
            with self.subTest(msg=msg):
                out = _run_coro(worker.run(PipelineContext(original_message=msg)))
                self.assertEqual(out.conversation_intent, "chitchat")
                self.assertEqual(out.rewritten_queries, [])
                self.assertEqual(out.rewritten_query, "")

    def test_chitchat_does_not_override_consultation_messages(self):
        worker = RewriteWorker(_StubLLMClient(configured=False))

        pairing_history = [
            {
                "role": "assistant",
                "text": "Bạn có muốn mình gợi ý thêm áo phối cùng không?",
            }
        ]
        out_pairing = _run_coro(
            worker.run(PipelineContext(original_message="Có, gợi ý giúp mình", history=pairing_history))
        )
        self.assertEqual(out_pairing.conversation_intent, "new_search")
        self.assertEqual(out_pairing.active_category, "ao")

        occasion_history = [
            {"role": "user", "text": "Cho mình xem áo khoác"},
            {"role": "assistant", "text": "Bạn dự định mặc áo khoác đi làm hay đi chơi ạ?"},
        ]
        out_occasion = _run_coro(
            worker.run(PipelineContext(original_message="Đi làm / Công sở", history=occasion_history))
        )
        self.assertEqual(out_occasion.conversation_intent, "new_search")
        self.assertEqual(out_occasion.active_category, "ao_khoac")

        out_alt = _run_coro(
            worker.run(PipelineContext(original_message="Tư vấn mẫu khác nhé", history=occasion_history))
        )
        self.assertEqual(out_alt.conversation_intent, "alternative")

        out_measure = _run_coro(
            worker.run(PipelineContext(original_message="mình cao 1m5 nặng 42kg"))
        )
        self.assertEqual(out_measure.conversation_intent, "new_search")

    def test_parse_rewrite_output_chitchat_preserves_empty_queries(self):
        raw = '{"intent": "chitchat", "is_vague": false, "active_products": [], "queries": []}'
        intent, is_vague, active, queries = _parse_rewrite_output(raw, "cảm ơn shop", 3)
        self.assertEqual(intent, "chitchat")
        self.assertFalse(is_vague)
        self.assertEqual(active, [])
        self.assertEqual(queries, [])

    def test_chat_pipeline_skips_retrieval_for_chitchat(self):
        class _CountingRetrievalWorker:
            def __init__(self) -> None:
                self.called = False

            async def run(self, context: PipelineContext) -> PipelineContext:
                self.called = True
                return context

        retrieval_worker = _CountingRetrievalWorker()
        pipeline = ChatPipeline(
            rewrite_worker=RewriteWorker(_StubLLMClient(configured=False)),
            retrieval_worker=retrieval_worker,
            response_worker=ResponseWorker(
                _StubLLMClient(
                    reply="Dạ không có gì ạ, chúc bạn một ngày vui vẻ! ✨\n<<QUICK_REPLIES>>[]<</QUICK_REPLIES>>"
                )
            ),
        )
        res = _run_coro(pipeline.execute(ChatRequest(message="Cảm ơn shop nhiều nhé")))
        self.assertFalse(retrieval_worker.called)
        self.assertEqual(res.products, [])
        self.assertEqual(res.quick_replies, [])

    def test_response_worker_chitchat_mode_and_unconfigured_fallback(self):
        ctx = PipelineContext(
            original_message="Thôi không cần tư vấn nữa",
            conversation_intent="chitchat",
            retrieved_items=[
                RetrievedItem(id="1", score=0.9, product_id="P1", product_name="ÁO KHOÁC TWEED K01")
            ],
        )
        stub = _StubLLMClient(
            reply="Dạ vâng, khi nào bạn cần tư vấn thêm cứ nhắn cho Selene nhé!"
        )
        worker = ResponseWorker(stub)
        out = _run_coro(worker.run(ctx))

        self.assertIn("CHẾ ĐỘ TRÒ CHUYỆN BÌNH THƯỜNG", stub.last_system_prompt)
        self.assertEqual(out.retrieved_items, [])
        self.assertEqual(out.quick_replies, [])

        fallback_worker = ResponseWorker(_StubLLMClient(configured=False))
        out_fallback = _run_coro(
            fallback_worker.run(
                PipelineContext(original_message="Chào shop", conversation_intent="chitchat")
            )
        )
        self.assertIn("Chào bạn", out_fallback.reply)
        self.assertEqual(out_fallback.quick_replies, [])

    def test_response_worker_clears_unmentioned_products_on_normal_reply(self):
        ctx = PipelineContext(
            original_message="Hôm nay thời tiết thế nào nhỉ",
            conversation_intent="new_search",
            retrieved_items=[
                RetrievedItem(id="1", score=0.8, product_id="P1", product_name="VÁY HOA NHÍ V01")
            ],
        )
        stub = _StubLLMClient(
            reply="Hôm nay thời tiết khá mát mẻ bạn nhé! Nếu cần mình hỗ trợ gì cứ nhắn nha."
        )
        worker = ResponseWorker(stub)
        out = _run_coro(worker.run(ctx))
        self.assertEqual(out.retrieved_items, [])


if __name__ == "__main__":
    unittest.main()

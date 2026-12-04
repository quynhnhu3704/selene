import asyncio
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.schemas.chat import ChatRequest
from app.schemas.context import PipelineContext
from app.services.chat_pipeline import ChatPipeline
from app.workers.response_worker import ResponseWorker
from app.workers.retrieval_worker import RetrievalWorker
from app.workers.rewrite_worker import RewriteWorker, _extract_price_filter


class _StubLLMClient:
    def __init__(self, reply: str | None = None, configured: bool = True) -> None:
        self._reply = reply
        self._configured = configured
        self.last_system_prompt: str | None = None
        self.last_messages = None

    def is_configured(self) -> bool:
        return self._configured

    async def generate(self, **kwargs) -> str | None:
        self.last_system_prompt = kwargs.get("system_prompt")
        self.last_messages = kwargs.get("messages")
        return self._reply


class _FailIfCalledRetrieval:
    def __init__(self) -> None:
        self.called = False

    async def run(self, context: PipelineContext) -> PipelineContext:
        self.called = True
        raise AssertionError("RetrievalWorker should not run for clarify/vague-cold-start requests")


class _FakeEmbeddingClient:
    async def embed_batch(self, texts: list[str], task: str = "retrieval.query") -> list[list[float]]:
        return [[0.1, 0.2, 0.3] for _ in texts]


class _FakeQdrantClient:
    def __init__(self, hits: list[dict]) -> None:
        self._hits = hits

    def search(self, query_vector: list[float], limit: int = 5) -> list[dict]:
        return list(self._hits)[:limit]


class TestClarifyNoUnnecessaryProducts(unittest.TestCase):
    def test_screenshot_case_filter_by_price_range_skips_retrieval_and_prompts_budget_chips(self):
        history = [
            {"role": "user", "text": "Tìm giúp mình đầm đen mặc đi viếng"},
            {
                "role": "assistant",
                "text": (
                    "Selene gợi ý bạn một số mẫu đầm đen phù hợp để mặc đi viếng:\n"
                    "1. **ĐẦM THIẾT KẾ D08402**: Đầm ôm xòe nhẹ dài qua gối thanh lịch."
                ),
            },
        ]
        rewrite = RewriteWorker(_StubLLMClient(configured=False))
        rewritten = asyncio.run(
            rewrite.run(PipelineContext(original_message="Lọc theo tầm giá", history=history))
        )
        self.assertEqual(rewritten.conversation_intent, "clarify")
        self.assertEqual(rewritten.clarify_topic, "budget")
        self.assertEqual(rewritten.active_category, "dam")
        self.assertEqual(rewritten.rewritten_queries, [])

        retrieval_guard = _FailIfCalledRetrieval()
        pipeline = ChatPipeline(
            rewrite_worker=RewriteWorker(_StubLLMClient(configured=False)),
            retrieval_worker=retrieval_guard,
            response_worker=ResponseWorker(_StubLLMClient(configured=False)),
        )
        res = asyncio.run(
            pipeline.execute(ChatRequest(message="Lọc theo tầm giá", history=history))
        )
        self.assertFalse(retrieval_guard.called)
        self.assertEqual(res.products, [])
        self.assertEqual(res.quick_replies, ["Dưới 500k", "500k - 1 triệu", "Trên 1 triệu"])

    def test_next_turn_budget_choice_keeps_category_and_filters_qdrant_by_price(self):
        history = [
            {"role": "user", "text": "Tìm giúp mình đầm đen mặc đi viếng"},
            {
                "role": "assistant",
                "text": "Selene gợi ý bạn một số mẫu đầm đen:\n1. **ĐẦM THIẾT KẾ D08402**: Thanh lịch.",
            },
            {"role": "user", "text": "Lọc theo tầm giá"},
            {
                "role": "assistant",
                "text": "Bạn muốn lọc các mẫu đầm / váy trong tầm giá khoảng bao nhiêu ạ?",
            },
        ]
        rewritten = asyncio.run(
            RewriteWorker(_StubLLMClient(configured=False)).run(
                PipelineContext(original_message="500k - 1 triệu", history=history)
            )
        )
        self.assertEqual(rewritten.conversation_intent, "new_search")
        self.assertEqual(rewritten.active_category, "dam")
        self.assertEqual(rewritten.price_filter, {"min": 500000.0, "max": 1000000.0})

        fake_hits = [
            {
                "id": "p1",
                "score": 0.92,
                "payload": {
                    "product_id": "P1",
                    "product_name": "Đầm Thiết Kế D08402",
                    "category_name": "Đầm",
                    "product_type": "dam",
                    "original_price": 1599000,
                    "discount_price": 1449000,
                },
            },
            {
                "id": "p2",
                "score": 0.88,
                "payload": {
                    "product_id": "P2",
                    "product_name": "Đầm Đen Thanh Lịch D01201",
                    "category_name": "Đầm",
                    "product_type": "dam",
                    "original_price": 850000,
                    "discount_price": 790000,
                },
            },
            {
                "id": "p3",
                "score": 0.84,
                "payload": {
                    "product_id": "P3",
                    "product_name": "Đầm Midi Cổ Vuông D00501",
                    "category_name": "Đầm",
                    "product_type": "dam",
                    "original_price": 450000,
                    "discount_price": 420000,
                },
            },
        ]
        retrieval = RetrievalWorker(_FakeEmbeddingClient(), _FakeQdrantClient(fake_hits))
        out = asyncio.run(retrieval.run(rewritten))
        self.assertEqual([item.product_id for item in out.retrieved_items], ["P2"])

    def test_extract_price_filter_variants(self):
        self.assertEqual(_extract_price_filter("Dưới 500k"), {"max": 500000.0})
        self.assertEqual(
            _extract_price_filter("500k - 1 triệu"),
            {"min": 500000.0, "max": 1000000.0},
        )
        self.assertEqual(_extract_price_filter("Trên 1 triệu"), {"min": 1000000.0})
        self.assertIsNone(_extract_price_filter("Mình cao 1m55 nặng 48kg mặc size 4"))

    def test_clarify_and_info_only_messages_skip_retrieval_and_return_no_products(self):
        cases = [
            ("Để mình gửi số đo", "measurement"),
            ("Lọc theo màu sắc", "color"),
            ("Bảng size bên shop như thế nào?", "size_guide"),
            ("Phí ship bao nhiêu?", "policy"),
            ("Chính sách đổi trả ra sao?", "policy"),
            ("Cách giặt vải lụa", "general_advice"),
            ("Da ngăm hợp màu gì?", "general_advice"),
        ]
        for msg, expected_topic in cases:
            with self.subTest(msg=msg):
                rewritten = asyncio.run(
                    RewriteWorker(_StubLLMClient(configured=False)).run(
                        PipelineContext(original_message=msg)
                    )
                )
                self.assertEqual(rewritten.conversation_intent, "clarify")
                self.assertEqual(rewritten.clarify_topic, expected_topic)
                self.assertEqual(rewritten.rewritten_queries, [])

                retrieval_guard = _FailIfCalledRetrieval()
                pipeline = ChatPipeline(
                    rewrite_worker=RewriteWorker(_StubLLMClient(configured=False)),
                    retrieval_worker=retrieval_guard,
                    response_worker=ResponseWorker(_StubLLMClient(configured=False)),
                )
                res = asyncio.run(pipeline.execute(ChatRequest(message=msg)))
                self.assertFalse(retrieval_guard.called)
                self.assertEqual(res.products, [])

    def test_cold_start_vague_query_skips_retrieval(self):
        retrieval_guard = _FailIfCalledRetrieval()
        pipeline = ChatPipeline(
            rewrite_worker=RewriteWorker(_StubLLMClient(configured=False)),
            retrieval_worker=retrieval_guard,
            response_worker=ResponseWorker(_StubLLMClient(configured=False)),
        )
        res = asyncio.run(pipeline.execute(ChatRequest(message="tư vấn đồ cho mình")))
        self.assertFalse(retrieval_guard.called)
        self.assertEqual(res.products, [])

    def test_negative_cases_still_retrieve_normally(self):
        worker = RewriteWorker(_StubLLMClient(configured=False))

        out_price_search = asyncio.run(
            worker.run(PipelineContext(original_message="Tìm đầm dưới 500k"))
        )
        self.assertEqual(out_price_search.conversation_intent, "new_search")
        self.assertEqual(out_price_search.active_category, "dam")
        self.assertEqual(out_price_search.price_filter, {"max": 500000.0})

        history = [
            {
                "role": "assistant",
                "text": "Selene gợi ý bạn mẫu:\n1. **ĐẦM THIẾT KẾ D08402**: Đầm đen.",
            }
        ]
        out_alt = asyncio.run(
            worker.run(PipelineContext(original_message="Còn mẫu nào rẻ hơn không", history=history))
        )
        self.assertEqual(out_alt.conversation_intent, "alternative")

        out_followup = asyncio.run(
            worker.run(
                PipelineContext(
                    original_message="Mình cao 1m6 nặng 52kg mặc size nào",
                    history=history,
                )
            )
        )
        self.assertEqual(out_followup.conversation_intent, "followup")

        out_new_search = asyncio.run(
            worker.run(PipelineContext(original_message="Tìm đầm đen đi viếng"))
        )
        self.assertEqual(out_new_search.conversation_intent, "new_search")


if __name__ == "__main__":
    unittest.main()

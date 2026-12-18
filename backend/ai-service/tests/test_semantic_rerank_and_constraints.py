import asyncio
import json
import unittest

from app.schemas.context import PipelineContext, RetrievedItem, UserPreferenceProfile
from app.workers.response_worker import ResponseWorker
from app.workers.retrieval_worker import (
    RetrievalWorker,
    _build_rerank_query,
    _prioritize_recommended_size,
)
from app.workers.rewrite_worker import _parse_rewrite_output


class _FakeReranker:
    def __init__(self, scores: list[tuple[int, float]] | None) -> None:
        self._scores = scores
        self.last_query = ""
        self.last_docs: list[str] = []

    def is_configured(self) -> bool:
        return True

    async def rerank(self, query: str, documents: list[str], top_n: int | None = None):
        self.last_query = query
        self.last_docs = documents
        return self._scores


class _DummyEmbedding:
    async def embed_batch(self, texts, task="retrieval.query"):
        return [[0.1] * 4 for _ in texts]


class _DummyQdrant:
    def search(self, query_vector, limit=5):
        return []


class _CapturingLLM:
    def __init__(self, reply: str) -> None:
        self._reply = reply
        self.last_system_prompt = ""
        self.last_user_payload: dict = {}

    def is_configured(self) -> bool:
        return True

    async def generate(self, messages, system_prompt="", **kwargs):
        self.last_system_prompt = system_prompt
        self.last_user_payload = json.loads(messages[-1]["content"])
        return self._reply


class TestSemanticRerankAndConstraints(unittest.TestCase):
    def test_parse_rewrite_output_extracts_must_have_constraints(self):
        raw = json.dumps(
            {
                "intent": "alternative",
                "is_vague": False,
                "active_products": ["QUẦN JEAN ỐNG SUÔNG Q01"],
                "queries": ["quần jean nữ cạp cao", "quần denim sáng màu"],
                "must_have_constraints": ["quần jean / chất liệu denim", "cạp cao"],
            },
            ensure_ascii=False,
        )
        intent, is_vague, active, queries, constraints = _parse_rewrite_output(raw, "thêm mẫu jean đi", 3)
        self.assertEqual(intent, "alternative")
        self.assertFalse(is_vague)
        self.assertEqual(active, ["QUẦN JEAN ỐNG SUÔNG Q01"])
        self.assertEqual(queries, ["quần jean nữ cạp cao", "quần denim sáng màu"])
        self.assertEqual(constraints, ["quần jean / chất liệu denim", "cạp cao"])

    def test_semantic_rerank_drops_mismatched_products_when_strong_matches_exist(self):
        reranker = _FakeReranker(scores=[(1, 0.82), (0, 0.12)])
        worker = RetrievalWorker(
            embedding_client=_DummyEmbedding(),
            qdrant_client=_DummyQdrant(),
            reranker_client=reranker,
        )
        ctx = PipelineContext(
            original_message="thêm mẫu jean đi",
            conversation_intent="alternative",
            active_category="quan_dai",
            active_category_label="Quần",
            must_have_constraints=["quần jean / chất liệu denim"],
        )
        hits = [
            {
                "id": "1",
                "score": 0.90,
                "payload": {
                    "product_id": "Q10542",
                    "product_name": "QUẦN SUÔNG THIẾT KẾ Q10542",
                    "materials": ["tho"],
                    "description": "Chất liệu: vải thô mềm mát, cạp cao ống suông.",
                },
            },
            {
                "id": "2",
                "score": 0.72,
                "payload": {
                    "product_id": "QJ01",
                    "product_name": "QUẦN JEAN ỐNG SUÔNG QJ01",
                    "materials": ["denim"],
                    "description": "Chất liệu: denim dày dặn, cạp cao hack dáng.",
                },
            },
        ]
        result = asyncio.run(worker._semantic_rerank_hits(hits, ctx, "thêm mẫu jean đi"))
        self.assertFalse(ctx.constraints_unmatched)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["payload"]["product_id"], "QJ01")
        self.assertIn("Chất liệu: vải thô", reranker.last_docs[0])

    def test_semantic_rerank_marks_unmatched_when_no_jeans_remain(self):
        reranker = _FakeReranker(scores=[(0, 0.14), (1, 0.11)])
        worker = RetrievalWorker(
            embedding_client=_DummyEmbedding(),
            qdrant_client=_DummyQdrant(),
            reranker_client=reranker,
        )
        ctx = PipelineContext(
            original_message="thêm mẫu jean đi",
            conversation_intent="alternative",
            active_category="quan_dai",
            active_category_label="Quần",
            must_have_constraints=["quần jean / chất liệu denim"],
        )
        hits = [
            {
                "id": "1",
                "score": 0.85,
                "payload": {
                    "product_id": "Q10542",
                    "product_name": "QUẦN SUÔNG THIẾT KẾ Q10542",
                    "materials": ["tho"],
                    "description": "Chất liệu: vải thô.",
                },
            },
            {
                "id": "2",
                "score": 0.80,
                "payload": {
                    "product_id": "Q07522",
                    "product_name": "QUẦN SUÔNG THIẾT KẾ Q07522",
                    "materials": ["tho"],
                    "description": "Chất liệu: vải tuyết mưa.",
                },
            },
        ]
        result = asyncio.run(worker._semantic_rerank_hits(hits, ctx, "thêm mẫu jean đi"))
        self.assertTrue(ctx.constraints_unmatched)
        self.assertEqual(len(result), 2)

    def test_prioritize_recommended_size_moves_in_stock_user_size_first(self):
        prefs = UserPreferenceProfile(recommended_size="Size 2")
        items = [
            RetrievedItem(
                id="1",
                score=0.9,
                product_id="Q10542",
                product_name="QUẦN A",
                payload={"stock_verified": True, "sizes": ["4", "6", "8"]},
            ),
            RetrievedItem(
                id="2",
                score=0.85,
                product_id="Q07522",
                product_name="QUẦN B",
                payload={"stock_verified": True, "sizes": ["Free size"]},
            ),
            RetrievedItem(
                id="3",
                score=0.80,
                product_id="Q09999",
                product_name="QUẦN C",
                payload={"stock_verified": True, "sizes": ["2", "4"]},
            ),
        ]
        ordered = _prioritize_recommended_size(items, prefs)
        self.assertEqual([it.product_id for it in ordered], ["Q07522", "Q09999", "Q10542"])

    def test_response_worker_passes_materials_and_unmatched_warning_to_llm(self):
        llm = _CapturingLLM(
            "Hiện Selene chưa có thêm mẫu quần jean mới ngoài các mẫu trên ạ. <<QUICK_REPLIES>>[]<</QUICK_REPLIES>>"
        )
        worker = ResponseWorker(llm_client=llm)
        ctx = PipelineContext(
            original_message="thêm mẫu jean đi",
            conversation_intent="alternative",
            active_category="quan_dai",
            active_category_label="Quần",
            must_have_constraints=["quần jean / chất liệu denim"],
            constraints_unmatched=True,
            retrieved_items=[
                RetrievedItem(
                    id="1",
                    score=0.14,
                    product_id="Q10542",
                    product_name="QUẦN SUÔNG THIẾT KẾ Q10542",
                    description="Chất liệu: vải thô mềm mát.",
                    payload={"materials": ["tho"], "rerank_score": 0.14, "stock_verified": True, "in_stock": True},
                )
            ],
        )
        out = asyncio.run(worker.run(ctx))
        self.assertEqual(llm.last_user_payload["must_have_constraints"], ["quần jean / chất liệu denim"])
        self.assertTrue(llm.last_user_payload["constraints_unmatched"])
        self.assertEqual(llm.last_user_payload["qdrant_results"][0]["materials"], ["tho"])
        self.assertIn("CẢNH BÁO ĐỐI CHIẾU YÊU CẦU BẮT BUỘC", llm.last_system_prompt)
        # Because LLM did not mention the mismatched Q10542, no wrong product card is returned!
        self.assertEqual(out.retrieved_items, [])

    def test_build_rerank_query_combines_constraints_and_category(self):
        ctx = PipelineContext(
            original_message="thêm mẫu đi",
            active_category_label="Quần",
            must_have_constraints=["quần jean / chất liệu denim", "cạp cao"],
            rewritten_query="quần jean nữ cạp cao",
        )
        q = _build_rerank_query(ctx, "thêm mẫu đi")
        self.assertIn("quần jean / chất liệu denim", q)
        self.assertIn("cạp cao", q)


if __name__ == "__main__":
    unittest.main()

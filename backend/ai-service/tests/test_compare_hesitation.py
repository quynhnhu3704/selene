import base64
import json
import sys
import unittest
from pathlib import Path

AI_SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(AI_SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_ROOT))

from app.schemas.chat import ChatImageItem, ChatRequest  # noqa: E402
from app.schemas.context import PipelineContext, RetrievedItem  # noqa: E402
from app.services.chat_pipeline import ChatPipeline  # noqa: E402
from app.workers.response_worker import ResponseWorker  # noqa: E402
from app.workers.rewrite_worker import RewriteWorker  # noqa: E402


class _FakeLLM:
    def __init__(self, configured: bool = False, reply: str = "") -> None:
        self._configured = configured
        self._reply = reply
        self.last_system_prompt: str = ""
        self.last_messages: list[dict[str, str]] = []

    def is_configured(self) -> bool:
        return self._configured

    async def generate(self, messages, system_prompt="", **kwargs):
        self.last_messages = messages
        self.last_system_prompt = system_prompt
        return self._reply


class _FakeRetrievalWorker:
    def __init__(self, items: list[RetrievedItem]) -> None:
        self.called = False
        self.items = items

    async def run(self, context: PipelineContext) -> PipelineContext:
        self.called = True
        context.retrieved_items = list(self.items)
        return context


class _FakeUserPrefService:
    async def build_preferences(self, **kwargs):
        from app.schemas.context import UserPreferenceProfile

        return UserPreferenceProfile()


class CompareHesitationTests(unittest.IsolatedAsyncioTestCase):
    def _history_with_two_dresses(self) -> list[dict[str, str]]:
        return [
            {"role": "user", "text": "Tư vấn cho mình đầm đi tiệc cưới"},
            {
                "role": "assistant",
                "text": (
                    "Selene gợi ý bạn một số mẫu phù hợp:\n"
                    "1. **ĐẦM MIDI XÒE LỤA D0101**: dáng midi xòe nhẹ, chất lụa mềm mại.\n"
                    "2. **ĐẦM ÔM BODY REN D0202**: phom ôm tôn dáng, chất ren sang trọng."
                ),
            },
        ]

    async def test_heuristic_rewrite_detects_hesitation_between_two_products_by_name(self) -> None:
        ctx = PipelineContext(
            original_message="Mình đang phân vân giữa ĐẦM MIDI XÒE LỤA D0101 và ĐẦM ÔM BODY REN D0202 để đi tiệc cưới",
            history=self._history_with_two_dresses(),
        )
        await RewriteWorker(_FakeLLM(configured=False)).run(ctx)
        self.assertEqual(ctx.conversation_intent, "compare")
        self.assertEqual(
            ctx.active_product_names,
            ["ĐẦM MIDI XÒE LỤA D0101", "ĐẦM ÔM BODY REN D0202"],
        )
        self.assertEqual(
            ctx.rewritten_queries,
            ["ĐẦM MIDI XÒE LỤA D0101", "ĐẦM ÔM BODY REN D0202"],
        )

    async def test_heuristic_rewrite_detects_indecision_by_ordinals(self) -> None:
        ctx = PipelineContext(
            original_message="Mình lưỡng lự giữa mẫu 1 và mẫu 2 quá, không biết chọn cái nào",
            history=self._history_with_two_dresses(),
        )
        await RewriteWorker(_FakeLLM(configured=False)).run(ctx)
        self.assertEqual(ctx.conversation_intent, "compare")
        self.assertEqual(
            ctx.active_product_names,
            ["ĐẦM MIDI XÒE LỤA D0101", "ĐẦM ÔM BODY REN D0202"],
        )

    async def test_llm_rewrite_keeps_empty_queries_when_comparing_images(self) -> None:
        ctx = PipelineContext(
            original_message="Nên chọn màu nào giữa 2 mẫu này",
            images=[{"mime_type": "image/jpeg", "data": base64.b64encode(b"\xff\xd8\xfffixture").decode()}],
        )
        llm = _FakeLLM(
            configured=True,
            reply='{"intent":"compare","is_vague":false,"active_products":[],"queries":[]}',
        )
        await RewriteWorker(llm).run(ctx)
        self.assertEqual(ctx.conversation_intent, "compare")
        self.assertEqual(ctx.active_product_names, [])
        self.assertEqual(ctx.rewritten_queries, [])

    async def test_pipeline_retrieves_compared_products_and_prompts_pros_cons_by_usage(self) -> None:
        items = [
            RetrievedItem(
                id="p1",
                score=0.95,
                product_id="p1",
                product_name="ĐẦM MIDI XÒE LỤA D0101",
                category="Đầm",
                original_price=750000,
                payload={"fit": "xòe", "length": "midi", "in_stock": True, "total_stock": 5},
                description="Đầm lụa mềm thoáng mát, dễ vận động.",
            ),
            RetrievedItem(
                id="p2",
                score=0.93,
                product_id="p2",
                product_name="ĐẦM ÔM BODY REN D0202",
                category="Đầm",
                original_price=890000,
                payload={"fit": "ôm", "length": "ngắn", "in_stock": True, "total_stock": 3},
                description="Đầm ren ôm sát tôn đường cong quyến rũ.",
            ),
        ]
        retrieval_worker = _FakeRetrievalWorker(items)
        llm_reply = (
            "Để bạn dễ chọn cho dịp đi tiệc cưới:\n"
            "1. **ĐẦM MIDI XÒE LỤA D0101**\n"
            "- Ưu điểm: Thoải mái, di chuyển dễ dàng suốt buổi tiệc.\n"
            "- Khuyết điểm: Ít ôm sát tôn đường cong bằng dáng body.\n"
            "2. **ĐẦM ÔM BODY REN D0202**\n"
            "- Ưu điểm: Tôn dáng nổi bật, sang trọng.\n"
            "- Khuyết điểm: Phom ôm có thể hơi gò bó khi ngồi lâu.\n"
            "<<QUICK_REPLIES>>[]<</QUICK_REPLIES>>"
        )
        response_llm = _FakeLLM(configured=True, reply=llm_reply)
        pipeline = ChatPipeline(
            rewrite_worker=RewriteWorker(_FakeLLM(configured=False)),
            retrieval_worker=retrieval_worker,
            response_worker=ResponseWorker(response_llm),
            user_preference_service=_FakeUserPrefService(),
        )
        req = ChatRequest(
            message="Mình đang phân vân giữa ĐẦM MIDI XÒE LỤA D0101 và ĐẦM ÔM BODY REN D0202 để đi tiệc cưới",
            history=self._history_with_two_dresses(),
        )
        res = await pipeline.execute(req)

        self.assertTrue(retrieval_worker.called)
        self.assertIn("Ưu điểm", response_llm.last_system_prompt)
        self.assertIn("Khuyết điểm", response_llm.last_system_prompt)
        self.assertIn("nhu cầu và mục đích sử dụng", response_llm.last_system_prompt)

        user_payload = json.loads(response_llm.last_messages[-1]["content"])
        self.assertEqual(user_payload["conversation_intent"], "compare")
        self.assertIn("đi tiệc cưới", user_payload["usage_context"])
        self.assertEqual(len(user_payload["qdrant_results"]), 2)
        self.assertEqual(res.products, [])
        self.assertEqual(res.quick_replies, [])
        self.assertIn("Ưu điểm", res.reply)
        self.assertIn("Khuyết điểm", res.reply)

    async def test_followup_and_compare_resolve_exact_ordinals_1_and_5(self) -> None:
        history = [
            {"role": "user", "text": "Gợi ý cho mình vài mẫu áo"},
            {
                "role": "assistant",
                "text": (
                    "Selene gợi ý bạn một số mẫu áo thiết kế phù hợp:\n"
                    "1. **ÁO PHAO CÓ MŨ AK66142**: Áo khoác phao dáng dài tone nâu be phối mũ ấm áp.\n"
                    "2. **ÁO THIẾT KẾ AK08252**: Áo len hồng nhạt chiết eo nhẹ.\n"
                    "3. **ÁO THIẾT KẾ CHẤM BI AK00522**: Áo vải thô chấm bi nền đen.\n"
                    "4. **ÁO SƠ MI TRẮNG SM0101**: Áo sơ mi trắng công sở thanh lịch.\n"
                    "5. **SƠ MI LỤA SM15242**: Áo sơ mi lụa tay bồng dáng suông tone nâu be thanh lịch."
                ),
            },
        ]

        ctx_followup = PipelineContext(
            original_message="tư vấn rõ hơn về sản phẩm 1 và 5",
            history=history,
        )
        await RewriteWorker(_FakeLLM(configured=False)).run(ctx_followup)
        self.assertEqual(ctx_followup.conversation_intent, "followup")
        self.assertEqual(
            ctx_followup.active_product_names,
            ["ÁO PHAO CÓ MŨ AK66142", "SƠ MI LỤA SM15242"],
        )

        ctx_compare = PipelineContext(
            original_message="mình đang phân vân giữa sản phẩm 1 và 5 để đi làm",
            history=history,
        )
        await RewriteWorker(_FakeLLM(configured=False)).run(ctx_compare)
        self.assertEqual(ctx_compare.conversation_intent, "compare")
        self.assertEqual(
            ctx_compare.active_product_names,
            ["ÁO PHAO CÓ MŨ AK66142", "SƠ MI LỤA SM15242"],
        )

    async def test_bare_numbers_only_resolve_exact_products_and_ignore_non_ordinals(self) -> None:
        history = [
            {"role": "user", "text": "Gợi ý cho mình vài mẫu áo sơ mi"},
            {
                "role": "assistant",
                "text": (
                    "Selene gợi ý bạn một số mẫu áo thiết kế phù hợp:\n"
                    "1. **ÁO PHAO CÓ MŨ AK66142**: Áo khoác phao dáng dài.\n"
                    "2. **ÁO THIẾT KẾ AK08252**: Áo len hồng nhạt.\n"
                    "3. **ÁO THIẾT KẾ CHẤM BI AK00522**: Áo vải thô chấm bi.\n"
                    "4. **SƠ MI HOẠ TIẾT SM08352**: Áo sơ mi voan tơ tay dài tone be phối họa tiết nhã nhặn.\n"
                    "5. **SƠ MI KẺ SM08172**: Áo sơ mi kẻ sọc trẻ trung thiết kế cổ ren cách điệu."
                ),
            },
        ]

        # Single bare number
        ctx_one = PipelineContext(original_message="4", history=history)
        await RewriteWorker(_FakeLLM(configured=False)).run(ctx_one)
        self.assertEqual(ctx_one.conversation_intent, "followup")
        self.assertEqual(ctx_one.active_product_names, ["SƠ MI HOẠ TIẾT SM08352"])

        # Two bare numbers without 'mẫu' / 'sản phẩm'
        ctx_two = PipelineContext(original_message="4 và 5", history=history)
        await RewriteWorker(_FakeLLM(configured=False)).run(ctx_two)
        self.assertEqual(ctx_two.conversation_intent, "followup")
        self.assertEqual(
            ctx_two.active_product_names,
            ["SƠ MI HOẠ TIẾT SM08352", "SƠ MI KẺ SM08172"],
        )

        # Bare numbers with comparison / hesitation
        ctx_cmp = PipelineContext(original_message="phân vân 4 với 5 đi làm", history=history)
        await RewriteWorker(_FakeLLM(configured=False)).run(ctx_cmp)
        self.assertEqual(ctx_cmp.conversation_intent, "compare")
        self.assertEqual(
            ctx_cmp.active_product_names,
            ["SƠ MI HOẠ TIẾT SM08352", "SƠ MI KẺ SM08172"],
        )

        ctx_cmp2 = PipelineContext(original_message="4 hay 5 hợp đi làm hơn", history=history)
        await RewriteWorker(_FakeLLM(configured=False)).run(ctx_cmp2)
        self.assertEqual(ctx_cmp2.conversation_intent, "compare")
        self.assertEqual(
            ctx_cmp2.active_product_names,
            ["SƠ MI HOẠ TIẾT SM08352", "SƠ MI KẺ SM08172"],
        )

        # Non-ordinal numbers (size 4, 50kg, 500k) must NOT pick product #4
        ctx_size = PipelineContext(original_message="50kg mặc size 4 vừa không", history=history)
        await RewriteWorker(_FakeLLM(configured=False)).run(ctx_size)
        self.assertNotEqual(ctx_size.active_product_names, ["SƠ MI HOẠ TIẾT SM08352"])


if __name__ == "__main__":
    unittest.main()

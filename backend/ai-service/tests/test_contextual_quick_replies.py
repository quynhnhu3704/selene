import asyncio
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.schemas.context import PipelineContext, RetrievedItem, UserPreferenceProfile
from app.workers.response_worker import (
    ACCESSORY_QUICK_REPLY,
    ORDER_QUICK_REPLY,
    ResponseWorker,
    _build_contextual_quick_replies,
    _ensure_single_product_accessory_quick_reply,
    _extract_quick_replies_from_reply,
    _filter_multi_product_quick_replies,
)
from app.workers.rewrite_worker import RewriteWorker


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


class TestContextualQuickReplies(unittest.TestCase):
    def test_screenshot_case_clothing_types_with_measurement_premise(self):
        reply = (
            "Với chiều cao 1m5 và nặng 42kg, bạn thường thích mặc set đồ, "
            "quần hay áo để Selene tư vấn thêm nhé? ✨"
        )
        chips = _build_contextual_quick_replies(reply, [])
        self.assertEqual(chips, ["Set đồ", "Quần", "Áo"])

    def test_occasion_question_does_not_leak_single_category(self):
        reply = "Chân váy bên mình có nhiều mẫu lắm ạ! Bạn dự định mặc đi làm hay đi chơi để mình chọn nhé?"
        chips = _build_contextual_quick_replies(reply, [])
        self.assertEqual(chips, ["Đi làm / Công sở", "Đi chơi / Cafe"])

    def test_length_question_returns_length_choices(self):
        reply = "Bạn thích chân váy dáng ngắn trên gối hay dáng dài midi ạ?"
        chips = _build_contextual_quick_replies(reply, [])
        self.assertEqual(chips, ["Dáng ngắn", "Dáng dài / Midi", "Xem cả hai"])

    def test_fit_question_returns_fit_choices(self):
        reply = "Bạn thích phom ôm tôn dáng hay phom suông thoải mái hơn?"
        chips = _build_contextual_quick_replies(reply, [])
        self.assertEqual(chips, ["Phom ôm tôn dáng", "Phom suông thoải mái", "Xem cả hai"])

    def test_pairing_question_returns_yes_no_mix_choices(self):
        reply = "Với 52kg bạn mặc size 4 rất vừa nhé! Bạn có muốn mình gợi ý thêm áo phối cùng không?"
        chips = _build_contextual_quick_replies(reply, [])
        self.assertEqual(chips, ["Có, gợi ý giúp mình", "Không cần đâu", "Xem mẫu khác nhé"])

    def test_measurement_request_with_active_product(self):
        reply = "Mẫu này có đủ size 2, 4, 6 nhé. Bạn cho mình xin thêm chiều cao và cân nặng để chọn size chuẩn nhất nha!"
        items = [RetrievedItem(id="1", score=0.9, product_id="P1", product_name="Váy A")]
        chips = _build_contextual_quick_replies(reply, items)
        self.assertEqual(
            chips,
            ["Để mình gửi số đo", "Tư vấn kỹ hơn mẫu này", ACCESSORY_QUICK_REPLY, "Xem mẫu khác nhé"],
        )

    def test_compare_intent_returns_empty(self):
        reply = "Mẫu 1 tôn dáng hơn còn mẫu 2 thoải mái hơn. Bạn thích mẫu nào?"
        self.assertEqual(_build_contextual_quick_replies(reply, [], "compare"), [])

    def test_extract_quick_replies_tag_and_strip(self):
        raw = (
            "Với chiều cao 1m5 và nặng 42kg, bạn thích mặc set đồ, quần hay áo nhé? ✨\n"
            '<<QUICK_REPLIES>>["Set đồ", "Quần", "Áo", "set đồ"]<</QUICK_REPLIES>>'
        )
        clean, chips = _extract_quick_replies_from_reply(raw)
        self.assertNotIn("QUICK_REPLIES", clean)
        self.assertEqual(chips, ["Set đồ", "Quần", "Áo"])

    def test_extract_empty_quick_replies_tag_preserves_empty_list(self):
        raw = "Cảm ơn bạn đã ghé Selene nhé! ✨\n<<QUICK_REPLIES>>[]<</QUICK_REPLIES>>"
        clean, chips = _extract_quick_replies_from_reply(raw)
        self.assertEqual(clean, "Cảm ơn bạn đã ghé Selene nhé! ✨")
        self.assertEqual(chips, [])

    def test_extract_unclosed_tag_strips_leak_and_returns_none(self):
        raw = 'Bạn thích mặc set đồ, quần hay áo?\n<<QUICK_REPLIES>>["Set đồ", "Quầ'
        clean, chips = _extract_quick_replies_from_reply(raw)
        self.assertEqual(clean, "Bạn thích mặc set đồ, quần hay áo?")
        self.assertIsNone(chips)

    def test_response_worker_cold_start_does_not_override_with_occasion_style(self):
        cold_prefs = UserPreferenceProfile(
            confidence_level="empty",
            missing_dimensions=["occasion", "style", "fit_length"],
        )
        ctx = PipelineContext(
            original_message="mình cao 1m5 nặng 42kg",
            is_vague_query=True,
            conversation_intent="new_search",
            user_preferences=cold_prefs,
        )
        worker = ResponseWorker(
            _StubLLMClient(
                "Với chiều cao 1m5 và nặng 42kg, bạn thường thích mặc set đồ, quần hay áo để Selene tư vấn thêm nhé? ✨"
            )
        )
        out = asyncio.run(worker.run(ctx))
        self.assertEqual(out.quick_replies, ["Set đồ", "Quần", "Áo"])

    def test_response_worker_uses_llm_generated_quick_replies(self):
        cold_prefs = UserPreferenceProfile(
            confidence_level="empty",
            missing_dimensions=["occasion", "style"],
        )
        ctx = PipelineContext(
            original_message="tư vấn đồ cho mình",
            is_vague_query=True,
            conversation_intent="new_search",
            user_preferences=cold_prefs,
        )
        worker = ResponseWorker(
            _StubLLMClient(
                "Bạn thích mặc váy liền hay chân váy rời ạ?\n"
                '<<QUICK_REPLIES>>["Váy liền", "Chân váy rời", "Xem cả hai"]<</QUICK_REPLIES>>'
            )
        )
        out = asyncio.run(worker.run(ctx))
        self.assertEqual(out.reply, "Bạn thích mặc váy liền hay chân váy rời ạ?")
        self.assertEqual(out.quick_replies, ["Váy liền", "Chân váy rời", "Xem cả hai"])

    def test_multi_product_contextual_quick_replies_exclude_single_product_actions(self):
        items = [
            RetrievedItem(id="1", score=0.9, product_id="P1", product_name="Đầm liền thiết kế A"),
            RetrievedItem(id="2", score=0.88, product_id="P2", product_name="Set đầm kèm áo B"),
        ]
        chips = _build_contextual_quick_replies(
            "Selene gửi bạn 2 mẫu đầm phù hợp nhé!",
            items,
        )
        self.assertEqual(chips, ["Lọc theo tầm giá", "Xem mẫu khác nhé"])

        compare_style_chips = _build_contextual_quick_replies(
            "Selene xin gửi phần so sánh nhanh các mẫu đầm vừa gợi ý để bạn dễ dàng lựa chọn theo sở thích nhé:",
            items,
        )
        self.assertEqual(compare_style_chips, ["Lọc theo tầm giá", "Xem mẫu khác nhé"])

    def test_filter_multi_product_quick_replies_strips_size_checkout_accessories(self):
        raw_chips = [
            "Tư vấn size",
            "Tư vấn chọn size giúp mình",
            "Chốt đơn",
            "Đặt hàng ngay",
            "Gợi ý phụ kiện",
            "Gợi ý cách phối đồ",
            "So sánh các mẫu trên",
            "Lọc theo tầm giá",
            "Xem mẫu khác nhé",
        ]
        self.assertEqual(
            _filter_multi_product_quick_replies(raw_chips, 2),
            ["Lọc theo tầm giá", "Xem mẫu khác nhé"],
        )
        self.assertEqual(
            _filter_multi_product_quick_replies(raw_chips, 1),
            [c for c in raw_chips if c != "So sánh các mẫu trên"],
        )

    def test_extract_quick_replies_strips_compare_chip(self):
        raw = (
            "Selene gợi ý 2 mẫu:\n"
            '<<QUICK_REPLIES>>["So sánh các mẫu trên", "Lọc theo tầm giá", "Xem mẫu khác nhé"]<</QUICK_REPLIES>>'
        )
        _, chips = _extract_quick_replies_from_reply(raw)
        self.assertEqual(chips, ["Lọc theo tầm giá", "Xem mẫu khác nhé"])

    def test_response_worker_filters_single_product_quick_replies_for_multiple_products(self):
        ctx = PipelineContext(
            original_message="gợi ý cho mình vài mẫu đầm đi tiệc",
            conversation_intent="new_search",
            retrieved_items=[
                RetrievedItem(id="1", score=0.9, product_id="P1", product_name="Đầm A"),
                RetrievedItem(id="2", score=0.85, product_id="P2", product_name="Đầm B"),
            ],
        )
        worker = ResponseWorker(
            _StubLLMClient(
                "Selene gợi ý bạn 2 mẫu phù hợp:\n"
                "1. **Đầm A**: Thanh lịch\n"
                "2. **Đầm B**: Trẻ trung\n"
                '<<QUICK_REPLIES>>["Tư vấn size", "Chốt đơn", "Gợi ý phụ kiện", "Xem mẫu khác nhé"]<</QUICK_REPLIES>>'
            )
        )
        out = asyncio.run(worker.run(ctx))
        self.assertEqual(out.quick_replies, ["Xem mẫu khác nhé"])

    def test_ensure_single_product_accessory_quick_reply_rules(self):
        # 1 product -> inserts accessory chip before "Xem mẫu khác nhé"
        self.assertEqual(
            _ensure_single_product_accessory_quick_reply(
                ["Tư vấn chọn size", "Xem mẫu khác nhé"],
                product_count=1,
            ),
            ["Tư vấn chọn size", ACCESSORY_QUICK_REPLY, "Xem mẫu khác nhé"],
        )
        # 4 chips -> keeps max 4 chips and preserves "Xem mẫu khác nhé"
        self.assertEqual(
            _ensure_single_product_accessory_quick_reply(
                ["Size 2", "Size 4", "Tư vấn kỹ hơn", "Xem mẫu khác nhé"],
                product_count=1,
            ),
            ["Size 2", "Size 4", ACCESSORY_QUICK_REPLY, "Xem mẫu khác nhé"],
        )
        # Already has accessory chip -> unchanged
        existing = ["Tư vấn size", "Gợi ý phụ kiện đi kèm", "Xem mẫu khác nhé"]
        self.assertEqual(
            _ensure_single_product_accessory_quick_reply(existing, product_count=1),
            existing,
        )
        # 2 products -> unchanged (no accessory chip added)
        self.assertEqual(
            _ensure_single_product_accessory_quick_reply(
                ["Lọc theo tầm giá", "Xem mẫu khác nhé"],
                product_count=2,
            ),
            ["Lọc theo tầm giá", "Xem mẫu khác nhé"],
        )
        # Accessory request turn -> strips accessory chip and ensures order chip
        self.assertEqual(
            _ensure_single_product_accessory_quick_reply(
                ["Tư vấn chọn size mẫu này", ACCESSORY_QUICK_REPLY, "Xem mẫu khác nhé"],
                product_count=1,
                is_accessory_request=True,
            ),
            ["Tư vấn chọn size mẫu này", ORDER_QUICK_REPLY, "Xem mẫu khác nhé"],
        )
        # Accessory request turn when LLM only returns 1 chip -> still appends order chip
        self.assertEqual(
            _ensure_single_product_accessory_quick_reply(
                ["Tư vấn chọn size mẫu này"],
                product_count=1,
                is_accessory_request=True,
            ),
            ["Tư vấn chọn size mẫu này", ORDER_QUICK_REPLY],
        )

    def test_response_worker_single_product_includes_accessory_chip(self):
        ctx = PipelineContext(
            original_message="tư vấn kỹ hơn mẫu Đầm A",
            conversation_intent="followup",
            retrieved_items=[
                RetrievedItem(id="1", score=0.9, product_id="P1", product_name="Đầm A"),
            ],
        )
        worker = ResponseWorker(
            _StubLLMClient(
                "Mẫu **Đầm A** có phom chữ A tôn eo rất đẹp. Bạn cho mình xin chiều cao cân nặng để chọn size nhé!\n"
                '<<QUICK_REPLIES>>["Để mình gửi số đo", "Xem mẫu khác nhé"]<</QUICK_REPLIES>>'
            )
        )
        out = asyncio.run(worker.run(ctx))
        self.assertEqual(
            out.quick_replies,
            ["Để mình gửi số đo", ACCESSORY_QUICK_REPLY, "Xem mẫu khác nhé"],
        )

    def test_response_worker_accessory_request_prompts_stylist_and_clears_clothing_cards(self):
        stub_llm = _StubLLMClient(
            "Với **Đầm A**, Selene gợi ý bạn phối các phụ kiện sau để tổng thể hài hòa:\n"
            "- **Trang sức**: Khuyên tai ngọc trai nhỏ.\n"
            "- **Giày**: Sandal quai mảnh màu nude.\n"
            "- **Túi xách**: Túi kẹp nách màu kem.\n"
            "- **Nón**: Nón cói vành vừa khi đi dạo phố.\n"
            "- **Mắt kính**: Kính mắt mèo gọng mảnh.\n"
            '<<QUICK_REPLIES>>["Tư vấn chọn size mẫu này", "Gợi ý phụ kiện đi kèm", "Xem mẫu khác nhé"]<</QUICK_REPLIES>>'
        )
        ctx = PipelineContext(
            original_message="Gợi ý phụ kiện đi kèm",
            conversation_intent="followup",
            is_accessory_request=True,
            active_product_names=["Đầm A"],
            retrieved_items=[
                RetrievedItem(id="1", score=0.9, product_id="P1", product_name="Đầm A"),
            ],
        )
        worker = ResponseWorker(stub_llm)
        out = asyncio.run(worker.run(ctx))

        self.assertIsNotNone(stub_llm.last_system_prompt)
        for keyword in ("Trang sức", "Giày", "Nón", "Mắt kính", "Túi xách"):
            self.assertIn(keyword, stub_llm.last_system_prompt)
        self.assertEqual(out.retrieved_items, [])
        self.assertEqual(
            out.quick_replies,
            ["Tư vấn chọn size mẫu này", ORDER_QUICK_REPLY, "Xem mẫu khác nhé"],
        )

    def test_response_worker_accessory_request_adds_order_chip_when_llm_returns_single_chip(self):
        stub_llm = _StubLLMClient(
            "Với **Đầm A**, Selene gợi ý bạn phối khuyên tai ngọc trai, sandal nude, túi kẹp nách, nón cói và kính gọng mảnh.\n"
            '<<QUICK_REPLIES>>["Tư vấn chọn size mẫu này"]<</QUICK_REPLIES>>'
        )
        ctx = PipelineContext(
            original_message="Gợi ý phụ kiện đi kèm",
            conversation_intent="followup",
            is_accessory_request=True,
            active_product_names=["Đầm A"],
            retrieved_items=[
                RetrievedItem(id="1", score=0.9, product_id="P1", product_name="Đầm A"),
            ],
        )
        out = asyncio.run(ResponseWorker(stub_llm).run(ctx))
        self.assertEqual(out.quick_replies, ["Tư vấn chọn size mẫu này", ORDER_QUICK_REPLY])

    def test_rewrite_worker_order_followup_after_accessory_preserves_active_product(self):
        history = [
            {
                "role": "assistant",
                "text": "Với **Đầm Midi Dáng Xòe D01**, Selene gợi ý bạn phối khuyên tai ngọc trai, giày cao gót nude, túi kẹp nách và kính gọng mảnh.",
            }
        ]
        ctx = PipelineContext(original_message="Lên đơn mẫu này", history=history)
        worker = RewriteWorker(_StubLLMClient(configured=False))
        out = asyncio.run(worker.run(ctx))

        self.assertEqual(out.conversation_intent, "followup")
        self.assertEqual(out.active_product_names, ["Đầm Midi Dáng Xòe D01"])
        self.assertIn("Đầm Midi Dáng Xòe D01", out.rewritten_queries)

    def test_rewrite_worker_accessory_followup_preserves_active_product(self):
        history = [
            {
                "role": "assistant",
                "text": "Mẫu **Đầm Midi Dáng Xòe D01** có chất voan nhẹ nhàng, rất hợp đi tiệc.",
            }
        ]
        ctx = PipelineContext(original_message="Gợi ý phụ kiện đi kèm", history=history)
        worker = RewriteWorker(_StubLLMClient(configured=False))
        out = asyncio.run(worker.run(ctx))

        self.assertEqual(out.conversation_intent, "followup")
        self.assertTrue(out.is_accessory_request)
        self.assertEqual(out.active_product_names, ["Đầm Midi Dáng Xòe D01"])
        self.assertIn("Đầm Midi Dáng Xòe D01", out.rewritten_queries)

    def test_custom_outfit_and_usage_context_skips_retrieval_and_passes_accessory_context(self):
        import json
        from app.schemas.chat import ChatRequest
        from app.services.chat_pipeline import ChatPipeline

        class _FailIfCalledRetrieval:
            async def run(self, context):
                raise AssertionError("RetrievalWorker should not run for custom-outfit accessory requests")

        history = [
            {"role": "assistant", "text": "Mẫu **Áo Sơ Mi Trắng A01** rất thanh lịch."}
        ]
        msg = "Mình mặc đầm lụa đen dáng dài cổ V đi tiệc cưới buổi tối, gợi ý phụ kiện đi kèm giúp mình"
        rewrite_worker = RewriteWorker(_StubLLMClient(configured=False))
        rewritten = asyncio.run(
            rewrite_worker.run(PipelineContext(original_message=msg, history=history))
        )
        self.assertTrue(rewritten.is_accessory_request)
        self.assertEqual(rewritten.active_product_names, [])
        self.assertEqual(rewritten.accessory_outfit_description, msg)
        self.assertIn("đi tiệc cưới", rewritten.accessory_usage_context)
        self.assertIn("buổi tối", rewritten.accessory_usage_context)

        stub_llm = _StubLLMClient(
            "Với đầm lụa đen dáng dài cổ V khi đi tiệc cưới buổi tối, bạn có thể phối:\n"
            "- **Trang sức**: Khuyên tai ngọc trai dáng thả.\n"
            "- **Giày**: Cao gót mũi nhọn ánh kim.\n"
            "- **Túi xách**: Clutch cầm tay.\n"
            '<<QUICK_REPLIES>>[]<</QUICK_REPLIES>>'
        )
        pipeline = ChatPipeline(
            rewrite_worker=RewriteWorker(_StubLLMClient(configured=False)),
            retrieval_worker=_FailIfCalledRetrieval(),
            response_worker=ResponseWorker(stub_llm),
        )
        res = asyncio.run(
            pipeline.execute(ChatRequest(message=msg, history=history))
        )
        self.assertEqual(res.products, [])
        self.assertEqual(res.quick_replies, [])
        self.assertIn("Mô tả trang phục", stub_llm.last_system_prompt)
        self.assertIn("Bối cảnh sử dụng trang phục", stub_llm.last_system_prompt)
        payload = json.loads(stub_llm.last_messages[-1]["content"])
        acc_ctx = payload["accessory_context"]
        self.assertFalse(acc_ctx["has_active_product"])
        self.assertEqual(acc_ctx["customer_outfit_description"], msg)
        self.assertIn("đi tiệc cưới", acc_ctx["usage_context"])

    def test_active_product_accessory_reads_history_usage_context_and_product_description(self):
        import json

        history = [
            {"role": "user", "text": "Tìm giúp mình đầm đi làm công sở"},
            {"role": "assistant", "text": "Mẫu **Đầm Midi Dáng Xòe D01** rất thanh lịch."},
        ]
        rewritten = asyncio.run(
            RewriteWorker(_StubLLMClient(configured=False)).run(
                PipelineContext(original_message="Gợi ý phụ kiện đi kèm", history=history)
            )
        )
        self.assertTrue(rewritten.is_accessory_request)
        self.assertEqual(rewritten.active_product_names, ["Đầm Midi Dáng Xòe D01"])
        self.assertIn("đi làm / công sở", rewritten.accessory_usage_context)

        stub_llm = _StubLLMClient(
            "Với **Đầm Midi Dáng Xòe D01** khi đi làm công sở, bạn phối:\n"
            "- **Trang sức**: Khuyên tai nụ ngọc trai.\n"
            "- **Giày**: Giày slingback kem.\n"
            "- **Túi xách**: Túi tote phom cứng.\n"
            '<<QUICK_REPLIES>>["Tư vấn chọn size mẫu này", "Xem mẫu khác nhé"]<</QUICK_REPLIES>>'
        )
        rewritten.retrieved_items = [
            RetrievedItem(
                id="1",
                score=0.92,
                product_id="P1",
                product_name="Đầm Midi Dáng Xòe D01",
                category_name="Đầm / Váy",
                description="Đầm midi cổ vuông chất tuyết mưa đứng phom màu kem sữa.",
                payload={"colors": ["Kem"], "length": "Midi", "fit": "Xòe"},
            )
        ]
        out = asyncio.run(ResponseWorker(stub_llm).run(rewritten))
        payload = json.loads(stub_llm.last_messages[-1]["content"])
        acc_ctx = payload["accessory_context"]
        self.assertTrue(acc_ctx["has_active_product"])
        self.assertIn("đi làm / công sở", acc_ctx["usage_context"])
        self.assertEqual(
            acc_ctx["active_products"][0]["description"],
            "Đầm midi cổ vuông chất tuyết mưa đứng phom màu kem sữa.",
        )
        self.assertEqual(
            out.quick_replies,
            ["Tư vấn chọn size mẫu này", ORDER_QUICK_REPLY, "Xem mẫu khác nhé"],
        )

    def test_two_turn_accessory_clarification_extracts_outfit_and_context(self):
        history = [
            {"role": "user", "text": "Gợi ý phụ kiện đi kèm giúp mình"},
            {
                "role": "assistant",
                "text": "Để Selene gợi ý phụ kiện chuẩn gu nhất, bạn chia sẻ giúp mình mô tả trang phục và bối cảnh sử dụng nhé!",
            },
        ]
        out = asyncio.run(
            RewriteWorker(_StubLLMClient(configured=False)).run(
                PipelineContext(original_message="Mình mặc váy hoa nhí pastel đi biển", history=history)
            )
        )
        self.assertTrue(out.is_accessory_request)
        self.assertEqual(out.active_product_names, [])
        self.assertEqual(out.accessory_outfit_description, "Mình mặc váy hoa nhí pastel đi biển")
        self.assertIn("du lịch / đi biển", out.accessory_usage_context)

    def test_unconfigured_llm_accessory_fallback_handles_missing_and_present_context(self):
        worker = ResponseWorker(_StubLLMClient(configured=False))

        missing_out = asyncio.run(
            worker.run(
                PipelineContext(
                    original_message="Gợi ý phụ kiện đi kèm",
                    conversation_intent="followup",
                    is_accessory_request=True,
                )
            )
        )
        self.assertIn("mô tả trang phục", missing_out.reply.lower())
        self.assertIn("bối cảnh sử dụng", missing_out.reply.lower())

        present_out = asyncio.run(
            worker.run(
                PipelineContext(
                    original_message="Gợi ý phụ kiện",
                    conversation_intent="followup",
                    is_accessory_request=True,
                    accessory_outfit_description="đầm lụa đen cổ V",
                    accessory_usage_context="đi tiệc cưới, buổi tối",
                )
            )
        )
        self.assertIn("đầm lụa đen cổ V", present_out.reply)
        self.assertIn("đi tiệc cưới, buổi tối", present_out.reply)
        self.assertEqual(present_out.quick_replies, [])


if __name__ == "__main__":
    unittest.main()

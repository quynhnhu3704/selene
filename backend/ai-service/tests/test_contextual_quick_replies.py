import asyncio
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.schemas.context import PipelineContext, RetrievedItem, UserPreferenceProfile
from app.workers.response_worker import (
    ResponseWorker,
    _build_contextual_quick_replies,
    _extract_quick_replies_from_reply,
    _filter_multi_product_quick_replies,
)


class _StubLLMClient:
    def __init__(self, reply: str | None) -> None:
        self._reply = reply

    def is_configured(self) -> bool:
        return True

    async def generate(self, **kwargs) -> str | None:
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
        self.assertEqual(chips, ["Để mình gửi số đo", "Tư vấn kỹ hơn mẫu này", "Xem mẫu khác nhé"])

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
        self.assertEqual(chips, ["So sánh các mẫu trên", "Lọc theo tầm giá", "Xem mẫu khác nhé"])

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
            ["So sánh các mẫu trên", "Lọc theo tầm giá", "Xem mẫu khác nhé"],
        )
        self.assertEqual(_filter_multi_product_quick_replies(raw_chips, 1), raw_chips)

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


if __name__ == "__main__":
    unittest.main()

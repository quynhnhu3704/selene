import sys
import unittest
from pathlib import Path

AI_SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(AI_SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_ROOT))

from app.core.prompts import CHAT_SYSTEM_PROMPT, REWRITE_SYSTEM_PROMPT  # noqa: E402
from app.schemas.context import PipelineContext  # noqa: E402
from app.workers.response_worker import ResponseWorker, _format_fallback_reply  # noqa: E402
from app.workers.rewrite_worker import (  # noqa: E402
    _detect_clarify_or_info_request,
    _is_order_handoff_message,
)


class _FakeLLM:
    def __init__(self, configured: bool = True, reply: str = "") -> None:
        self._configured = configured
        self._reply = reply

    def is_configured(self) -> bool:
        return self._configured

    async def generate(self, messages, system_prompt="", **kwargs):
        return self._reply


class StorePoliciesTests(unittest.IsolatedAsyncioTestCase):
    def test_chat_system_prompt_contains_all_store_policies_and_handoff_rule(self) -> None:
        # Return & refund policy
        self.assertIn("đổi, trả miễn phí tại nhà", CHAT_SYSTEM_PROMPT)
        self.assertIn("tem mác đầy đủ", CHAT_SYSTEM_PROMPT)
        self.assertIn("hoàn tiền 100%", CHAT_SYSTEM_PROMPT)
        self.assertIn("gửi email hướng dẫn", CHAT_SYSTEM_PROMPT)

        # Payment policy
        self.assertIn("COD", CHAT_SYSTEM_PROMPT)
        self.assertIn("Chuyển khoản ngân hàng", CHAT_SYSTEM_PROMPT)
        self.assertIn("SePay", CHAT_SYSTEM_PROMPT)
        self.assertIn("VietQR", CHAT_SYSTEM_PROMPT)
        self.assertIn("order_code", CHAT_SYSTEM_PROMPT)

        # Cancellation policy
        self.assertIn("Chính sách hủy đơn hàng", CHAT_SYSTEM_PROMPT)
        self.assertIn("Chờ xác nhận", CHAT_SYSTEM_PROMPT)
        self.assertIn("không được phép tự hủy", CHAT_SYSTEM_PROMPT)
        self.assertIn("hoàn lại tồn kho", CHAT_SYSTEM_PROMPT)

        # Unclear-case handoff tag instruction
        self.assertIn("<<HANDOFF_TO_STAFF>>", CHAT_SYSTEM_PROMPT)

    def test_rewrite_prompt_mentions_policy_clarify_examples(self) -> None:
        self.assertIn("hoàn tiền", REWRITE_SYSTEM_PROMPT)
        self.assertIn("SePay", REWRITE_SYSTEM_PROMPT)
        self.assertIn("hủy đơn", REWRITE_SYSTEM_PROMPT)

    def test_policy_questions_route_to_policy_clarify_not_order_handoff(self) -> None:
        messages = [
            "Chính sách đổi trả bên shop thế nào?",
            "Mặc không vừa có đổi trả được không?",
            "Hàng lỗi có được hoàn tiền không?",
            "Shop hỗ trợ những phương thức thanh toán nào?",
            "Thanh toán QR qua SePay thế nào ạ?",
            "Có thanh toán COD không shop?",
            "Chuyển khoản ngân hàng thế nào?",
            "Mình muốn hủy đơn hàng được không?",
            "Đơn chuyển khoản có tự huỷ được không?",
            "Phí ship bao nhiêu ạ?",
            "Kiểm tra đơn hàng giúp mình với",
            "Cho mình gặp nhân viên hỗ trợ",
        ]
        for message in messages:
            with self.subTest(message=message):
                self.assertFalse(_is_order_handoff_message(message))
                self.assertEqual(_detect_clarify_or_info_request(message), "policy")

    def test_fallback_policy_replies_cover_known_policies_without_handoff(self) -> None:
        return_ctx = PipelineContext(
            original_message="Hàng lỗi có được hoàn tiền hoặc đổi trả không?",
            conversation_intent="clarify",
            clarify_topic="policy",
        )
        return_reply = _format_fallback_reply(return_ctx)
        self.assertIn("miễn phí tại nhà", return_reply)
        self.assertIn("hoàn tiền 100%", return_reply)
        self.assertFalse(return_ctx.handoff_to_staff)

        payment_ctx = PipelineContext(
            original_message="Shop có thanh toán QR SePay và COD không?",
            conversation_intent="clarify",
            clarify_topic="policy",
        )
        payment_reply = _format_fallback_reply(payment_ctx)
        self.assertIn("COD", payment_reply)
        self.assertIn("Chuyển khoản ngân hàng", payment_reply)
        self.assertIn("SePay", payment_reply)
        self.assertFalse(payment_ctx.handoff_to_staff)

        cancel_ctx = PipelineContext(
            original_message="Mình có tự hủy đơn hàng được không?",
            conversation_intent="clarify",
            clarify_topic="policy",
        )
        cancel_reply = _format_fallback_reply(cancel_ctx)
        self.assertIn("COD", cancel_reply)
        self.assertIn("Chờ xác nhận", cancel_reply)
        self.assertIn("không được phép tự hủy", cancel_reply)
        self.assertFalse(cancel_ctx.handoff_to_staff)

    async def test_fallback_unclear_or_uncovered_policy_hands_off_to_staff(self) -> None:
        worker = ResponseWorker(_FakeLLM(configured=False))
        for msg in (
            "Phí ship đi tỉnh bao nhiêu ạ?",
            "Cửa hàng mở cửa mấy giờ?",
            "Kiểm tra đơn hàng giúp mình",
        ):
            with self.subTest(msg=msg):
                ctx = PipelineContext(
                    original_message=msg,
                    conversation_intent="clarify",
                    clarify_topic="policy",
                )
                result = await worker.run(ctx)
                self.assertTrue(result.handoff_to_staff)
                self.assertEqual(result.handoff_reason, "unclear_or_policy_support")
                self.assertEqual(result.source, "handoff")
                self.assertEqual(result.quick_replies, [])
                self.assertIn("nhân viên hỗ trợ Selene", result.reply)

    async def test_llm_handoff_tag_triggers_staff_handoff_and_strips_tag(self) -> None:
        worker = ResponseWorker(
            _FakeLLM(
                configured=True,
                reply=(
                    "Về phí ship cụ thể theo khu vực, Selene xin phép chuyển cuộc trò chuyện sang "
                    "**nhân viên hỗ trợ Selene** để báo chính xác cho bạn nhé! ✨\n"
                    "<<HANDOFF_TO_STAFF>>\n"
                    "<<QUICK_REPLIES>>[]<</QUICK_REPLIES>>"
                ),
            )
        )
        ctx = PipelineContext(
            original_message="Phí ship đi Đà Nẵng bao nhiêu shop?",
            conversation_intent="clarify",
            clarify_topic="policy",
        )
        result = await worker.run(ctx)
        self.assertTrue(result.handoff_to_staff)
        self.assertEqual(result.handoff_reason, "unclear_or_policy_support")
        self.assertEqual(result.source, "handoff")
        self.assertEqual(result.quick_replies, [])
        self.assertNotIn("<<HANDOFF_TO_STAFF>>", result.reply)
        self.assertNotIn("<<QUICK_REPLIES>>", result.reply)


if __name__ == "__main__":
    unittest.main()

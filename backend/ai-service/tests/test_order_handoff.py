import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.schemas.chat import ChatRequest
from app.schemas.context import PipelineContext
from app.services.chat_pipeline import ChatPipeline
from app.workers.response_worker import ResponseWorker
from app.workers.rewrite_worker import RewriteWorker, _is_order_handoff_message


class _StubLLMClient:
    def __init__(self, reply: str | None = None, configured: bool = True) -> None:
        self._reply = reply
        self._configured = configured
        self.called = False

    def is_configured(self) -> bool:
        return self._configured

    async def generate(self, **kwargs) -> str | None:
        self.called = True
        return self._reply


class _FailIfCalledRetrieval:
    async def run(self, context):
        raise AssertionError("RetrievalWorker should not run when handing off to staff")


class TestOrderHandoff(unittest.TestCase):
    def test_positive_order_handoff_phrases(self):
        positives = [
            "Chốt đơn",
            "Lên đơn mẫu này",
            "Mình chốt mẫu này size 4 nhé",
            "Đặt hàng giúp mình",
            "Cho mình lấy bộ này màu đen",
            "Mua luôn mẫu này",
            "Ship cho mình mẫu này nhé",
            "Ok chốt luôn ạ",
            "Thanh toán luôn nhé shop",
        ]
        for text in positives:
            with self.subTest(text=text):
                self.assertTrue(_is_order_handoff_message(text))

    def test_negative_non_order_handoff_phrases(self):
        negatives = [
            "Mình muốn mua váy đi tiệc",
            "Tìm mua áo sơ mi công sở",
            "Phí ship bao nhiêu ạ?",
            "Mình đặt hàng rồi",
            "Chưa chốt đâu để mình xem thêm",
            "Kiểm tra đơn hàng giúp mình",
            "Cảm ơn shop",
            "Cách đặt hàng trên web sao ạ?",
        ]
        for text in negatives:
            with self.subTest(text=text):
                self.assertFalse(_is_order_handoff_message(text))

    def test_pipeline_order_handoff_with_active_product_skips_retrieval_and_llm(self):
        history = [
            {
                "role": "assistant",
                "text": "Mẫu **Đầm Midi Dáng Xòe D01** có size 4 rất vừa với bạn ạ.",
            }
        ]
        llm_stub = _StubLLMClient("Should not be called", configured=True)
        pipeline = ChatPipeline(
            rewrite_worker=RewriteWorker(_StubLLMClient(configured=False)),
            retrieval_worker=_FailIfCalledRetrieval(),
            response_worker=ResponseWorker(llm_stub),
        )
        res = asyncio.run(
            pipeline.execute(ChatRequest(message="Lên đơn mẫu này", history=history))
        )
        self.assertTrue(res.handoff_to_staff)
        self.assertEqual(res.handoff_reason, "order_intent")
        self.assertEqual(res.products, [])
        self.assertEqual(res.quick_replies, [])
        self.assertEqual(res.source, "handoff")
        self.assertIn("Đầm Midi Dáng Xòe D01", res.reply)
        self.assertIn("nhân viên", res.reply.casefold())
        self.assertFalse(llm_stub.called)

    def test_pipeline_order_handoff_without_active_product(self):
        llm_stub = _StubLLMClient("Should not be called", configured=True)
        pipeline = ChatPipeline(
            rewrite_worker=RewriteWorker(_StubLLMClient(configured=False)),
            retrieval_worker=_FailIfCalledRetrieval(),
            response_worker=ResponseWorker(llm_stub),
        )
        res = asyncio.run(
            pipeline.execute(ChatRequest(message="Chốt đơn giúp mình nhé", history=[]))
        )
        self.assertTrue(res.handoff_to_staff)
        self.assertEqual(res.handoff_reason, "order_intent")
        self.assertEqual(res.products, [])
        self.assertEqual(res.quick_replies, [])
        self.assertEqual(res.source, "handoff")
        self.assertIn("nhân viên", res.reply.casefold())
        self.assertFalse(llm_stub.called)

    def test_llm_rewrite_order_handoff_intent_preserves_active_products(self):
        llm_json = json.dumps(
            {
                "intent": "order_handoff",
                "is_vague": False,
                "active_products": ["ÁO SƠ MI LỤA S02"],
                "queries": [],
            },
            ensure_ascii=False,
        )
        worker = RewriteWorker(_StubLLMClient(llm_json, configured=True))
        with patch("app.workers.rewrite_worker.settings.rewrite_llm_enabled", True):
            out = asyncio.run(
                worker.run(
                    PipelineContext(
                        original_message="Ok mình chốt áo này nhé",
                        history=[
                            {
                                "role": "assistant",
                                "text": "Mẫu **ÁO SƠ MI LỤA S02** có sẵn size 2, 4 ạ.",
                            }
                        ],
                    )
                )
            )
        self.assertTrue(out.handoff_to_staff)
        self.assertEqual(out.handoff_reason, "order_intent")
        self.assertEqual(out.active_product_names, ["ÁO SƠ MI LỤA S02"])
        self.assertEqual(out.conversation_intent, "followup")

    def test_order_handoff_after_accessory_advice_excludes_accessories_and_keeps_garment(self):
        history = [
            {
                "role": "assistant",
                "text": (
                    "Để tổng thể với **ĐẦM TIỆC ĐÍNH CƯỜM D09022** sang trọng và nổi bật hơn, "
                    "Selene gợi ý bạn phối cùng các phụ kiện sau nhé:\n"
                    "- **Trang sức**: Khuyên tai dáng mảnh đính đá.\n"
                    "- **Giày / Dép**: Giày cao gót mũi nhọn ánh kim.\n"
                    "- **Túi xách**: Clutch cầm tay phom nhỏ gọn.\n"
                    "- **Nón / Mũ**: Nên lược bỏ khi dự tiệc tối.\n"
                    "- **Mắt kính**: Có thể bỏ qua khi dự tiệc buổi tối."
                ),
            }
        ]
        rewrite_worker = RewriteWorker(_StubLLMClient(configured=False))
        rewritten = asyncio.run(
            rewrite_worker.run(PipelineContext(original_message="Lên đơn mẫu này", history=history))
        )
        self.assertEqual(rewritten.active_product_names, ["ĐẦM TIỆC ĐÍNH CƯỜM D09022"])

        pipeline = ChatPipeline(
            rewrite_worker=RewriteWorker(_StubLLMClient(configured=False)),
            retrieval_worker=_FailIfCalledRetrieval(),
            response_worker=ResponseWorker(_StubLLMClient("Should not be called", configured=True)),
        )
        res = asyncio.run(
            pipeline.execute(ChatRequest(message="Lên đơn mẫu này", history=history))
        )
        self.assertTrue(res.handoff_to_staff)
        self.assertIn("ĐẦM TIỆC ĐÍNH CƯỜM D09022", res.reply)
        for forbidden in ("Trang sức", "Giày", "Dép", "Túi xách", "Nón", "Mũ", "Mắt kính"):
            self.assertNotIn(forbidden, res.reply)

    def test_garment_with_pocket_word_tui_is_not_filtered(self):
        history = [
            {
                "role": "assistant",
                "text": "Mẫu **ÁO KHOÁC TÚI HỘP K05** rất cá tính và đứng phom.",
            }
        ]
        rewritten = asyncio.run(
            RewriteWorker(_StubLLMClient(configured=False)).run(
                PipelineContext(original_message="Chốt đơn mẫu này", history=history)
            )
        )
        self.assertEqual(rewritten.active_product_names, ["ÁO KHOÁC TÚI HỘP K05"])


if __name__ == "__main__":
    unittest.main()

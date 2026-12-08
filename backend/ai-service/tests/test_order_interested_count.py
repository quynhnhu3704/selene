import unittest
from unittest.mock import AsyncMock, MagicMock

from app.schemas.context import PipelineContext
from app.workers.response_worker import ResponseWorker
from app.workers.rewrite_worker import RewriteWorker


def _mock_llm(configured: bool = False, result: str = "") -> MagicMock:
    llm = MagicMock()
    llm.is_configured.return_value = configured
    llm.generate = AsyncMock(return_value=result)
    return llm


class OrderInterestedCountTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_auto_pick_when_customer_has_not_selected_from_suggestions(self):
        """Bot suggested 5 dresses, customer says 'chốt đơn' without showing interest in any -> must NOT auto-pick all 5 or item #1."""
        history = [
            {"role": "user", "text": "cho mình xem váy đi tiệc"},
            {
                "role": "assistant",
                "text": (
                    "Selene gợi ý bạn:\n"
                    "1. **ĐẦM DỰ TIỆC D0001**: dáng xòe thanh lịch.\n"
                    "2. **ĐẦM DỰ TIỆC D0002**: cổ vuông tôn dáng.\n"
                    "3. **ĐẦM DỰ TIỆC D0003**: tay bồng nhẹ nhàng.\n"
                    "4. **ĐẦM DỰ TIỆC D0004**: dáng midi sang trọng.\n"
                    "5. **ĐẦM DỰ TIỆC D0005**: chất lụa mềm mại."
                ),
            },
        ]
        for msg in ("chốt đơn", "lên đơn giúp mình", "mình muốn mua"):
            ctx = PipelineContext(original_message=msg, session_id="s-no-pick", history=history)
            await RewriteWorker(_mock_llm()).run(ctx)
            self.assertEqual(ctx.active_product_names, [], msg=msg)
            self.assertEqual(ctx.conversation_intent, "order_handoff", msg=msg)
            self.assertTrue(ctx.handoff_to_staff, msg=msg)

    async def test_no_auto_pick_single_suggested_product_if_customer_ignored_or_rejected_it(self):
        """Bot returned only 1 set earlier, customer ignored/rejected it and chose 1 dress -> must count ONLY 1 dress."""
        history = [
            {"role": "user", "text": "cho xem set bộ từ 1 đến 2 triệu"},
            {
                "role": "assistant",
                "text": (
                    "Selene gợi ý bạn:\n"
                    "1. **SET BỘ THIẾT KẾ SB0123**: vải thô thanh lịch."
                ),
            },
            {"role": "user", "text": "bộ này không hợp lắm, cho xem váy đi tiệc"},
            {
                "role": "assistant",
                "text": (
                    "Selene gợi ý bạn:\n"
                    "1. **ĐẦM DỰ TIỆC D0001**: dáng xòe.\n"
                    "2. **ĐẦM DỰ TIỆC D0002**: dáng midi."
                ),
            },
        ]
        ctx = PipelineContext(
            original_message="[Về sản phẩm: ĐẦM DỰ TIỆC D0002] lên đơn mẫu này",
            session_id="s-reject",
            history=history,
        )
        await RewriteWorker(_mock_llm()).run(ctx)
        self.assertEqual(ctx.conversation_intent, "order_confirm")
        self.assertEqual(ctx.active_product_names, ["ĐẦM DỰ TIỆC D0002"])
        await ResponseWorker(_mock_llm()).run(ctx)
        self.assertIn("1 sản phẩm", ctx.reply)
        self.assertIn("Vâng, tôi muốn đặt 1 sản phẩm trên", ctx.quick_replies)

    async def test_reply_prefix_plus_mau_nay_does_not_auto_add_first_item(self):
        """Clicking 'Lên đơn mẫu này' on item #3 must NOT also add item #1."""
        history = [
            {"role": "user", "text": "cho xem chân váy"},
            {
                "role": "assistant",
                "text": (
                    "Selene gợi ý bạn:\n"
                    "1. **CHÂN VÁY A Z0001**: dáng chữ A.\n"
                    "2. **CHÂN VÁY B Z0002**: dáng xòe.\n"
                    "3. **CHÂN VÁY C Z0003**: dáng midi."
                ),
            },
        ]
        ctx = PipelineContext(
            original_message="[Về sản phẩm: CHÂN VÁY C Z0003] Lên đơn mẫu này",
            session_id="s-prefix",
            history=history,
        )
        await RewriteWorker(_mock_llm()).run(ctx)
        self.assertEqual(ctx.conversation_intent, "order_confirm")
        self.assertEqual(ctx.active_product_names, ["CHÂN VÁY C Z0003"])

    async def test_counts_more_than_8_interested_products_with_no_fixed_cap(self):
        """Customer expresses interest in 10 distinct products -> must count all 10 (no hardcoded 4/5/8 cap)."""
        history = []
        expected = []
        for idx in range(1, 11):
            name = f"ĐẦM THIẾT KẾ D00{idx:02d}"
            expected.append(name)
            history.append({"role": "user", "text": f"cho xem mẫu {idx}"})
            history.append(
                {
                    "role": "assistant",
                    "text": (
                        f"1. **{name}**: thiết kế thanh lịch.\n"
                        f"2. **ĐẦM PHỤ X00{idx:02d}**: mẫu khác."
                    ),
                }
            )
            history.append({"role": "user", "text": f"[Về sản phẩm: {name}] tư vấn kỹ hơn mẫu này"})
            history.append({"role": "assistant", "text": f"Mẫu **{name}** rất tôn dáng ạ."})

        ctx = PipelineContext(original_message="chốt đơn giúp mình", session_id="s-10", history=history)
        await RewriteWorker(_mock_llm()).run(ctx)
        self.assertEqual(ctx.conversation_intent, "order_confirm")
        self.assertEqual(len(ctx.active_product_names), 10)
        self.assertEqual(ctx.active_product_names, expected)

        await ResponseWorker(_mock_llm()).run(ctx)
        self.assertIn("**10 sản phẩm**", ctx.reply)
        self.assertIn("Vâng, tôi muốn đặt 10 sản phẩm trên", ctx.quick_replies)

        # Removing item #10 works (no 1-5 or 1-9 ordinal cap)
        history_after = [
            *history,
            {"role": "user", "text": ctx.original_message},
            {"role": "assistant", "text": ctx.reply},
        ]
        ctx_rm = PipelineContext(original_message="bỏ mẫu 10 đi", session_id="s-10", history=history_after)
        await RewriteWorker(_mock_llm()).run(ctx_rm)
        self.assertEqual(ctx_rm.conversation_intent, "order_confirm")
        self.assertEqual(len(ctx_rm.active_product_names), 9)
        self.assertNotIn("ĐẦM THIẾT KẾ D0010", ctx_rm.active_product_names)

    async def test_multiple_ordinals_in_single_message_counts_exact_selected(self):
        """Customer picks 'mẫu 2 với mẫu 4' from 5 suggestions -> counts exactly those 2."""
        history = [
            {"role": "user", "text": "cho xem áo sơ mi"},
            {
                "role": "assistant",
                "text": (
                    "Selene gợi ý bạn:\n"
                    "1. **ÁO SƠ MI A0001**: trắng tinh khôi.\n"
                    "2. **ÁO SƠ MI A0002**: xanh pastel.\n"
                    "3. **ÁO SƠ MI A0003**: kem nhẹ nhàng.\n"
                    "4. **ÁO SƠ MI A0004**: đen thanh lịch.\n"
                    "5. **ÁO SƠ MI A0005**: hồng phấn."
                ),
            },
        ]
        ctx = PipelineContext(
            original_message="lấy mẫu 2 với mẫu 4 cho mình nhé",
            session_id="s-multi-ord",
            history=history,
        )
        await RewriteWorker(_mock_llm()).run(ctx)
        self.assertEqual(ctx.conversation_intent, "order_confirm")
        self.assertEqual(ctx.active_product_names, ["ÁO SƠ MI A0002", "ÁO SƠ MI A0004"])

    async def test_explicit_all_shown_order_selects_all_without_cap(self):
        """Customer explicitly says 'lấy hết các mẫu trên' -> counts all shown items."""
        history = [
            {"role": "user", "text": "cho xem áo kiểu"},
            {
                "role": "assistant",
                "text": (
                    "Selene gợi ý bạn:\n"
                    "1. **ÁO KIỂU K0001**: cổ tim.\n"
                    "2. **ÁO KIỂU K0002**: tay phồng.\n"
                    "3. **ÁO KIỂU K0003**: cổ vuông."
                ),
            },
        ]
        ctx = PipelineContext(
            original_message="lấy hết các mẫu trên giúp mình",
            session_id="s-all",
            history=history,
        )
        await RewriteWorker(_mock_llm()).run(ctx)
        self.assertEqual(ctx.conversation_intent, "order_confirm")
        self.assertEqual(
            ctx.active_product_names,
            ["ÁO KIỂU K0001", "ÁO KIỂU K0002", "ÁO KIỂU K0003"],
        )

    async def test_removed_product_stays_removed_after_browsing_for_more(self):
        """If customer removed item A during order_confirm, then added item C, item A must not reappear."""
        history = [
            {"role": "user", "text": "tìm váy"},
            {
                "role": "assistant",
                "text": (
                    "1. **VÁY A V0001**: dáng xòe.\n"
                    "2. **VÁY B V0002**: dáng ôm."
                ),
            },
            {"role": "user", "text": "lấy mẫu 1 và mẫu 2"},
            {
                "role": "assistant",
                "text": (
                    "Dạ vâng ạ! Selene đã rà soát lại lịch sử trò chuyện và tổng hợp **2 sản phẩm** "
                    "của shop bạn đang quan tâm để chuẩn bị lên đơn:\n"
                    "1. **VÁY A V0001**\n"
                    "2. **VÁY B V0002**\n"
                    "Nếu bạn đã ưng **2 sản phẩm** trên và muốn đặt ngay, bạn chỉ cần bấm xác nhận bên dưới."
                ),
            },
            {"role": "user", "text": "bỏ mẫu 1 đi"},
            {
                "role": "assistant",
                "text": (
                    "Dạ vâng ạ! Selene đã rà soát lại lịch sử trò chuyện và tổng hợp **1 sản phẩm** "
                    "của shop bạn đang quan tâm để chuẩn bị lên đơn:\n"
                    "1. **VÁY B V0002**\n"
                    "Nếu bạn đã ưng **1 sản phẩm** trên và muốn đặt ngay, bạn chỉ cần bấm xác nhận bên dưới."
                ),
            },
            {"role": "user", "text": "Thêm sản phẩm khác"},
            {"role": "assistant", "text": "Dạ bạn muốn thêm sản phẩm như thế nào ạ?"},
            {"role": "user", "text": "cho xem áo sơ mi"},
            {
                "role": "assistant",
                "text": (
                    "1. **ÁO SƠ MI C A0003**: trắng.\n"
                    "2. **ÁO SƠ MI D A0004**: kem."
                ),
            },
            {"role": "user", "text": "mẫu 1 đẹp quá"},
            {"role": "assistant", "text": "Mẫu **ÁO SƠ MI C A0003** rất thanh lịch ạ!"},
        ]
        ctx = PipelineContext(original_message="chốt đơn nhé", session_id="s-rm-add", history=history)
        await RewriteWorker(_mock_llm()).run(ctx)
        self.assertEqual(ctx.conversation_intent, "order_confirm")
        self.assertEqual(ctx.active_product_names, ["VÁY B V0002", "ÁO SƠ MI C A0003"])


if __name__ == "__main__":
    unittest.main()

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.schemas.chat import ChatRequest
from app.schemas.context import PipelineContext, RetrievedItem, UserPreferenceProfile
from app.schemas.styling import Anchor, Garment, Outfit, OutfitItem, StylingPlan
from app.services.chat_pipeline import ChatPipeline
from app.services.styling_response import respond_styling
from app.workers.response_worker import ResponseWorker, _upcoming_season_hint
from app.workers.retrieval_worker import RetrievalWorker
from app.workers.rewrite_worker import (
    RewriteWorker,
    extract_primary_category,
    extract_requested_category,
)


def _mock_llm(configured: bool = False, result: str | None = None):
    return SimpleNamespace(
        is_configured=lambda: configured,
        generate=AsyncMock(return_value=result),
    )


class VagueCategoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_vague_outfit_request_marks_vague_and_skips_retrieval(self):
        msg = "shop ơi, mình muốn mua một trang phục đẹp để mặc trong tuần này"
        ctx = PipelineContext(original_message=msg, session_id="s1")

        await RewriteWorker(_mock_llm()).run(ctx)

        self.assertEqual(ctx.conversation_intent, "new_search")
        self.assertTrue(ctx.is_vague_query)
        self.assertEqual(ctx.active_category, "")

        # Verify ChatPipeline skips retrieval even if user has high-confidence preferences
        retrieval_worker = SimpleNamespace(run=AsyncMock())
        llm = _mock_llm(
            configured=True,
            result=(
                "Selene rất sẵn lòng tư vấn cho bạn! Bạn đang muốn mua loại quần áo nào "
                "(váy/đầm, áo, quần hay set đồ) để mình dễ gợi ý nhé?\n"
                '<<QUICK_REPLIES>>["Váy / Đầm", "Áo", "Quần", "Set đồ"]<</QUICK_REPLIES>>'
            ),
        )
        pref_service = SimpleNamespace(
            build_preferences=AsyncMock(
                return_value=UserPreferenceProfile(
                    confidence_level="high",
                    preferred_categories=["Áo sơ mi"],
                )
            )
        )
        pipeline = ChatPipeline(
            rewrite_worker=RewriteWorker(_mock_llm()),
            retrieval_worker=retrieval_worker,
            response_worker=ResponseWorker(llm),
            user_preference_service=pref_service,
        )

        response = await pipeline.execute(ChatRequest(message=msg, session_id="s1"))

        retrieval_worker.run.assert_not_called()
        self.assertEqual(response.products, [])
        self.assertEqual(response.quick_replies, ["Váy / Đầm", "Áo", "Quần", "Set đồ"])
        llm.generate.assert_awaited_once()
        system_prompt = llm.generate.await_args.kwargs["system_prompt"]
        self.assertIn("CHẾ ĐỘ HỎI LÀM RÕ LOẠI QUẦN ÁO", system_prompt)
        self.assertIn("CHỈ hỏi ĐÚNG 1 CÂU về loại quần áo", system_prompt)

    async def test_vague_request_fallback_asks_only_category_step_by_step(self):
        msg = "shop ơi, mình muốn mua một trang phục đẹp để mặc trong tuần này"
        ctx = PipelineContext(original_message=msg, session_id="s1")

        await RewriteWorker(_mock_llm()).run(ctx)
        await ResponseWorker(_mock_llm(configured=False)).run(ctx)

        self.assertIn("loại quần áo nào", ctx.reply.lower())
        self.assertNotIn("hoàn cảnh nào", ctx.reply.lower())
        self.assertEqual(ctx.quick_replies, ["Váy / Đầm", "Áo", "Quần", "Set đồ"])

    async def test_mismatched_llm_quick_replies_are_aligned_with_question(self):
        msg = "shop ơi, mình muốn mua một trang phục đẹp để mặc trong tuần này"
        ctx = PipelineContext(original_message=msg, session_id="s1", is_vague_query=True)
        llm = _mock_llm(
            configured=True,
            result=(
                "Không biết bạn đang tìm trang phục cho dịp nào (như đi làm, đi chơi hay dự tiệc) "
                "để Selene chọn mẫu chuẩn gu nhất cho bạn nha?\n"
                '<<QUICK_REPLIES>>["Váy / Đầm", "Áo", "Quần", "Set đồ"]<</QUICK_REPLIES>>'
            ),
        )
        await ResponseWorker(llm).run(ctx)
        self.assertEqual(ctx.quick_replies, ["Đi làm / Công sở", "Đi chơi / Cafe", "Dự tiệc"])

    async def test_vague_request_with_occasion_acknowledges_occasion_and_asks_category(self):
        msg = "mình muốn mua đồ đi tiệc cuối tuần"
        ctx = PipelineContext(original_message=msg, session_id="s1")

        await RewriteWorker(_mock_llm()).run(ctx)
        self.assertTrue(ctx.is_vague_query)
        self.assertEqual(ctx.active_category, "")

        llm = _mock_llm(
            configured=True,
            result=(
                "Để dự tiệc cuối tuần thật nổi bật, bạn đang muốn tìm loại quần áo nào "
                "(váy/đầm, set đồ, áo hay quần) ạ?\n"
                '<<QUICK_REPLIES>>["Váy / Đầm", "Set đồ", "Áo", "Quần"]<</QUICK_REPLIES>>'
            ),
        )
        await ResponseWorker(llm).run(ctx)
        system_prompt = llm.generate.await_args.kwargs["system_prompt"]
        self.assertIn("dự tiệc / sự kiện", system_prompt)
        self.assertEqual(ctx.quick_replies, ["Váy / Đầm", "Set đồ", "Áo", "Quần"])

        # Fallback path also respects the already-provided occasion
        ctx_fb = PipelineContext(original_message=msg, session_id="s2")
        await RewriteWorker(_mock_llm()).run(ctx_fb)
        await ResponseWorker(_mock_llm(configured=False)).run(ctx_fb)
        self.assertIn("loại quần áo nào", ctx_fb.reply.lower())
        self.assertNotIn("hoàn cảnh nào", ctx_fb.reply.lower())

    async def test_generic_quan_ao_is_vague_but_quan_ao_dai_is_not(self):
        self.assertEqual(extract_primary_category("mình muốn mua quần áo đẹp"), ("", ""))
        self.assertEqual(extract_primary_category("mình muốn mua quần áo dài"), ("quan_ao_dai", "Áo dài"))

        ctx_vague = PipelineContext(original_message="mình muốn mua quần áo đẹp", session_id="s1")
        await RewriteWorker(_mock_llm()).run(ctx_vague)
        self.assertTrue(ctx_vague.is_vague_query)
        self.assertEqual(ctx_vague.active_category, "")

        ctx_ao_dai = PipelineContext(original_message="mình muốn mua quần áo dài", session_id="s1")
        await RewriteWorker(_mock_llm()).run(ctx_ao_dai)
        self.assertFalse(ctx_ao_dai.is_vague_query)
        self.assertEqual(ctx_ao_dai.active_category, "quan_ao_dai")

    async def test_specific_category_and_non_vague_queries_unaffected(self):
        for msg, expected_cat in [
            ("mình muốn mua váy đẹp mặc trong tuần này", "dam"),
            ("cho mình xem áo sơ mi trắng", "ao"),
            ("mua set bộ công sở", "set_bo"),
        ]:
            ctx = PipelineContext(original_message=msg, session_id="s1")
            await RewriteWorker(_mock_llm()).run(ctx)
            self.assertFalse(ctx.is_vague_query, msg=msg)
            self.assertEqual(ctx.active_category, expected_cat, msg=msg)

    async def test_missing_usage_context_suggests_and_asks_purpose_instead_of_details(self):
        history = [
            {"role": "user", "text": "shop ơi, mình muốn mua một trang phục đẹp để mặc trong tuần này"},
            {
                "role": "assistant",
                "text": (
                    "Bạn đang muốn mua loại quần áo nào và dự định mặc trong hoàn cảnh nào "
                    "(đi làm, đi chơi, dự tiệc hay mặc hằng ngày)?"
                ),
            },
        ]
        items = [
            RetrievedItem(id="1", score=0.9, product_id="p1", product_name="SET BỘ ÁO KIỂU S01", category_name="Set bộ"),
            RetrievedItem(id="2", score=0.85, product_id="p2", product_name="SET BỘ CÔNG SỞ S02", category_name="Set bộ"),
        ]
        ctx = PipelineContext(
            original_message="Set đồ",
            session_id="s1",
            history=history,
            conversation_intent="new_search",
            active_category="set_bo",
            active_category_label="Set bộ",
            retrieved_items=items,
        )
        llm = _mock_llm(
            configured=True,
            result=(
                "Selene gợi ý bạn một số mẫu set bộ nổi bật:\n"
                "1. **SET BỘ ÁO KIỂU S01**: thiết kế thanh lịch, dễ mặc.\n"
                "2. **SET BỘ CÔNG SỞ S02**: phom gọn gàng, tôn dáng.\n"
                "Bạn dự định mặc set bộ này cho dịp nào để Selene tư vấn sát hơn nhé?\n"
                '<<QUICK_REPLIES>>["Đi làm / Công sở", "Đi chơi / Cafe", "Dự tiệc", "Mặc hằng ngày"]<</QUICK_REPLIES>>'
            ),
        )
        await ResponseWorker(llm).run(ctx)
        system_prompt = llm.generate.await_args.kwargs["system_prompt"]
        self.assertIn("LƯU Ý KHI CHƯA RÕ MỤC ĐÍCH SỬ DỤNG TRANG PHỤC", system_prompt)
        self.assertIn("TUYỆT ĐỐI KHÔNG", system_prompt)
        self.assertEqual(ctx.quick_replies, ["Đi làm / Công sở", "Đi chơi / Cafe", "Dự tiệc", "Mặc hằng ngày"])

        # Fallback path also suggests products and asks purpose with occasion quick replies
        ctx_fb = PipelineContext(
            original_message="Set đồ",
            session_id="s2",
            history=history,
            conversation_intent="new_search",
            active_category="set_bo",
            active_category_label="Set bộ",
            retrieved_items=items,
        )
        await ResponseWorker(_mock_llm(configured=False)).run(ctx_fb)
        self.assertIn("SET BỘ ÁO KIỂU S01", ctx_fb.reply)
        self.assertIn("dịp nào", ctx_fb.reply.lower())
        self.assertEqual(ctx_fb.quick_replies, ["Đi làm / Công sở", "Đi chơi / Cafe", "Dự tiệc", "Mặc hằng ngày"])

    async def test_known_usage_context_does_not_inject_missing_purpose_prompt(self):
        items = [
            RetrievedItem(id="1", score=0.9, product_id="p1", product_name="SET BỘ CÔNG SỞ S02", category_name="Set bộ"),
        ]
        ctx = PipelineContext(
            original_message="Set đồ đi làm",
            session_id="s1",
            conversation_intent="new_search",
            active_category="set_bo",
            active_category_label="Set bộ",
            retrieved_items=items,
        )
        llm = _mock_llm(
            configured=True,
            result=(
                "Selene gợi ý bạn mẫu phù hợp đi làm:\n"
                "1. **SET BỘ CÔNG SỞ S02**: phom thanh lịch, đứng dáng.\n"
                '<<QUICK_REPLIES>>["Tư vấn chọn size mẫu này", "Gợi ý phụ kiện đi kèm", "Xem mẫu khác nhé"]<</QUICK_REPLIES>>'
            ),
        )
        await ResponseWorker(llm).run(ctx)
        system_prompt = llm.generate.await_args.kwargs["system_prompt"]
        self.assertNotIn("LƯU Ý KHI CHƯA RÕ MỤC ĐÍCH SỬ DỤNG TRANG PHỤC", system_prompt)

    async def test_consecutive_two_step_discovery_category_then_occasion_then_advise(self):
        retrieval_worker = SimpleNamespace(
            run=AsyncMock(
                side_effect=lambda c: c.model_copy(
                    update={
                        "retrieved_items": [
                            RetrievedItem(
                                id="1",
                                score=0.9,
                                product_id="p1",
                                product_name="SET BỘ CÔNG SỞ S02",
                                category_name="Set bộ",
                            )
                        ]
                    }
                )
            )
        )
        pipeline = ChatPipeline(
            rewrite_worker=RewriteWorker(_mock_llm()),
            retrieval_worker=retrieval_worker,
            response_worker=ResponseWorker(_mock_llm(configured=False)),
        )

        # Turn 1: vague opening (missing both category and occasion) -> asks category, NO retrieval
        r1 = await pipeline.execute(
            ChatRequest(
                message="shop ơi, mình muốn mua một trang phục đẹp để mặc trong tuần này",
                session_id="s1",
            )
        )
        retrieval_worker.run.assert_not_called()
        self.assertEqual(r1.products, [])
        self.assertIn("loại quần áo nào", r1.reply.lower())
        self.assertEqual(r1.quick_replies, ["Váy / Đầm", "Áo", "Quần", "Set đồ"])

        # Turn 2: user picks category "Set đồ", still missing occasion -> asks occasion, NO retrieval yet
        history_t2 = [
            {"role": "user", "text": "shop ơi, mình muốn mua một trang phục đẹp để mặc trong tuần này"},
            {"role": "assistant", "text": r1.reply},
        ]
        r2 = await pipeline.execute(
            ChatRequest(message="Set đồ", session_id="s1", history=history_t2)
        )
        retrieval_worker.run.assert_not_called()
        self.assertEqual(r2.products, [])
        self.assertIn("hoàn cảnh nào", r2.reply.lower())
        self.assertEqual(
            r2.quick_replies,
            ["Đi làm / Công sở", "Đi chơi / Cafe", "Dự tiệc", "Du lịch / Đi biển"],
        )

        # Turn 3: user picks occasion "Đi làm / Công sở" -> NOW retrieves and advises products
        history_t3 = [
            *history_t2,
            {"role": "user", "text": "Set đồ"},
            {"role": "assistant", "text": r2.reply},
        ]
        r3 = await pipeline.execute(
            ChatRequest(message="Đi làm / Công sở", session_id="s1", history=history_t3)
        )
        retrieval_worker.run.assert_awaited_once()
        self.assertEqual(len(r3.products), 1)
        self.assertIn("SET BỘ CÔNG SỞ S02", r3.reply)

    async def test_consecutive_two_step_discovery_reverse_order_occasion_then_category(self):
        history_t2 = [
            {"role": "user", "text": "shop ơi, mình muốn mua một trang phục đẹp để mặc trong tuần này"},
            {"role": "assistant", "text": "Bạn dự định mặc trang phục cho dịp nào (đi làm, đi chơi, dự tiệc)?"},
        ]
        # Turn 2: user answers occasion first, still missing category -> marks vague, no retrieval
        ctx2 = PipelineContext(original_message="Đi làm / Công sở", session_id="s1", history=history_t2)
        await RewriteWorker(_mock_llm()).run(ctx2)
        self.assertTrue(ctx2.is_vague_query)
        self.assertEqual(ctx2.active_category, "")

        # Turn 3: user now answers category "Set đồ" -> combines category + occasion and searches
        history_t3 = [
            *history_t2,
            {"role": "user", "text": "Đi làm / Công sở"},
            {"role": "assistant", "text": "Bạn đang muốn mua loại quần áo nào (váy/đầm, áo, quần hay set đồ)?"},
        ]
        ctx3 = PipelineContext(original_message="Set đồ", session_id="s1", history=history_t3)
        await RewriteWorker(_mock_llm()).run(ctx3)
        self.assertEqual(ctx3.conversation_intent, "new_search")
        self.assertFalse(ctx3.is_vague_query)
        self.assertEqual(ctx3.active_category, "set_bo")
        self.assertTrue(any("đi làm" in q.casefold() for q in ctx3.rewritten_queries))

    async def test_requested_category_picks_shirt_when_pairing_with_skirt(self):
        self.assertEqual(
            extract_requested_category("chân váy này hợp với áo nào"),
            ("ao", "Áo"),
        )
        self.assertEqual(
            extract_requested_category("mình cao 1m5 nặng 44kg, tìm áo hợp với chân váy đen trong hình"),
            ("ao", "Áo"),
        )

    async def test_image_shirt_request_never_retrieves_skirt(self):
        ctx = PipelineContext(
            original_message="mình cao 1m5 nặng 44kg, cho xem áo hợp với chân váy đen trong hình",
            session_id="s1",
            images=[{"data": "fixture", "mime_type": "image/jpeg"}],
        )
        # Even if Rewrite LLM mistakenly emits skirt queries, RewriteWorker forces shirt queries
        rewrite_llm = _mock_llm(
            configured=True,
            result='{"intent":"new_search","is_vague":false,"active_products":[],"queries":["chân váy dài đen dáng xòe","chân váy midi đen"]}',
        )
        await RewriteWorker(rewrite_llm).run(ctx)
        self.assertEqual(ctx.active_category, "ao")
        self.assertFalse(any("chân váy" in q.casefold() for q in ctx.rewritten_queries))
        self.assertTrue(any("áo" in q.casefold() for q in ctx.rewritten_queries))

        # And RetrievalWorker NEVER falls back to skirt hits when active_category == "ao"
        skirt_hit = {
            "id": "sk1",
            "score": 0.95,
            "payload": {"product_id": "sk1", "product_name": "CHÂN VÁY THIẾT KẾ DÀI ĐEN", "category_name": "Chân váy"},
        }
        shirt_hit = {
            "id": "sh1",
            "score": 0.88,
            "payload": {"product_id": "sh1", "product_name": "ÁO KIỂU TRẮNG NHẸ NHÀNG", "category_name": "Áo"},
        }
        embed_client = SimpleNamespace(embed_batch=AsyncMock(side_effect=[[[0.1], [0.2]], [[0.3]]]))
        qdrant_client = SimpleNamespace(search=lambda query_vector, limit: [shirt_hit] if query_vector == [0.3] else [skirt_hit])

        await RetrievalWorker(embed_client, qdrant_client).run(ctx)
        self.assertEqual([item.product_id for item in ctx.retrieved_items], ["sh1"])

    async def test_pairing_with_existing_garment_prompts_observation_vibe_and_season(self):
        ctx = PipelineContext(
            original_message="mình cao 1m5 nặng 44kg, cho xem áo hợp với chân váy đen trong hình",
            session_id="s1",
            images=[{"data": "fixture", "mime_type": "image/jpeg"}],
            conversation_intent="new_search",
            active_category="ao",
            active_category_label="Áo",
            retrieved_items=[
                RetrievedItem(
                    id="sh1",
                    score=0.9,
                    product_id="sh1",
                    product_name="ÁO KIỂU TRẮNG NHẸ NHÀNG",
                    category_name="Áo",
                )
            ],
        )
        llm = _mock_llm(
            configured=True,
            result=(
                "Theo quan sát sơ lược, chân váy của bạn dáng dài màu đen rất dễ phối "
                "(đây chỉ là mô tả sơ lược theo quan sát, nếu bạn muốn mô tả kỹ hơn cứ nhắn thêm nhé).\n"
                "1. **ÁO KIỂU TRẮNG NHẸ NHÀNG**: phối cùng chân váy đen tạo vẻ thanh lịch, rất hợp diện dịp Noel và Tết sắp tới.\n"
                '<<QUICK_REPLIES>>["Tư vấn chọn size mẫu này", "Gợi ý phụ kiện đi kèm", "Xem mẫu khác nhé"]<</QUICK_REPLIES>>'
            ),
        )
        await ResponseWorker(llm).run(ctx)
        system_prompt = llm.generate.await_args.kwargs["system_prompt"]
        self.assertIn("CHẾ ĐỘ PHỐI ĐỒ VỚI TRANG PHỤC CÓ SẴN CỦA KHÁCH", system_prompt)
        self.assertIn("mô tả sơ lược theo quan sát", system_prompt)
        self.assertIn("khi phối 2 món với nhau sẽ tạo phong cách gì", system_prompt)
        self.assertIn(_upcoming_season_hint(), system_prompt)

    async def test_styling_customer_anchor_includes_observation_disclaimer_and_season(self):
        plan = StylingPlan(
            session_id="s1",
            anchor=Anchor(
                source="customer",
                garment=Garment(garment_type="chan_vay", colors=["Đen"], length="dai"),
            ),
            styles=["cong_so"],
        )
        outfit = Outfit(
            outfit_id="o1",
            title="Bộ phối 1",
            items=[OutfitItem(product_id="sh1", role="ao")],
            total_price=350000,
            reason="Màu trung tính hài hòa.",
            rule_ids=["r1"],
        )
        ctx = PipelineContext(
            original_message="phối áo với chân váy này",
            session_id="s1",
            conversation_intent="styling",
            styling_plan=plan,
            outfits=[outfit],
        )
        await respond_styling(ctx, _mock_llm(configured=False))
        self.assertIn("mô tả sơ lược theo quan sát", ctx.reply)
        self.assertIn(_upcoming_season_hint(), ctx.reply)
        self.assertIn(_upcoming_season_hint(), ctx.outfits[0].reason)

    async def test_pairing_pick_item_question_never_produces_bare_category_chips(self):
        items = [
            RetrievedItem(id="sh1", score=0.9, product_id="sh1", product_name="ÁO KIỂU TRẮNG A01", category_name="Áo"),
            RetrievedItem(id="sh2", score=0.85, product_id="sh2", product_name="ÁO SƠ MI KEM A02", category_name="Áo"),
        ]
        # Case 1: LLM outputs good chips -> must NOT be overwritten with ["Áo", "Chân váy"]
        ctx1 = PipelineContext(
            original_message="cho xem áo hợp với chân váy đen trong hình",
            session_id="s1",
            images=[{"data": "fixture", "mime_type": "image/jpeg"}],
            conversation_intent="new_search",
            active_category="ao",
            active_category_label="Áo",
            retrieved_items=items,
        )
        llm1 = _mock_llm(
            configured=True,
            result=(
                "1. **ÁO KIỂU TRẮNG A01**: thanh lịch.\n"
                "2. **ÁO SƠ MI KEM A02**: trẻ trung.\n"
                "Bạn thích mẫu áo nào để phối cùng chân váy này nhất ạ?\n"
                '<<QUICK_REPLIES>>["Lọc theo tầm giá", "Xem mẫu khác nhé"]<</QUICK_REPLIES>>'
            ),
        )
        await ResponseWorker(llm1).run(ctx1)
        self.assertEqual(ctx1.quick_replies, ["Lọc theo tầm giá", "Xem mẫu khác nhé"])

        # Case 2: Even if LLM outputs ["Áo", "Chân váy"], guardrail strips bare categories
        ctx2 = ctx1.model_copy(deep=True)
        llm2 = _mock_llm(
            configured=True,
            result=(
                "1. **ÁO KIỂU TRẮNG A01**: thanh lịch.\n"
                "2. **ÁO SƠ MI KEM A02**: trẻ trung.\n"
                "Bạn thích mẫu áo nào để phối cùng chân váy này nhất ạ?\n"
                '<<QUICK_REPLIES>>["Áo", "Chân váy"]<</QUICK_REPLIES>>'
            ),
        )
        await ResponseWorker(llm2).run(ctx2)
        self.assertEqual(ctx2.quick_replies, ["Lọc theo tầm giá", "Xem mẫu khác nhé"])

    async def test_order_intent_scans_full_history_and_lists_all_interested_items(self):
        history = [
            {"role": "user", "text": "cho mình xem chân váy đen"},
            {
                "role": "assistant",
                "text": (
                    "Selene gợi ý bạn:\n"
                    "1. **CHÂN VÁY MIDI Z02482**: dáng midi thanh lịch.\n"
                    "2. **CHÂN VÁY XÒE Z09999**: dáng xòe nhẹ."
                ),
            },
            {"role": "user", "text": "[Về sản phẩm: CHÂN VÁY MIDI Z02482] tư vấn kỹ hơn mẫu này"},
            {"role": "assistant", "text": "Mẫu **CHÂN VÁY MIDI Z02482** chất vải đứng phom rất tôn dáng ạ."},
            {"role": "user", "text": "gợi ý thêm áo phối cùng"},
            {
                "role": "assistant",
                "text": (
                    "Selene gợi ý bạn các mẫu áo:\n"
                    "1. **ÁO KIỂU TRẮNG A0123**: cổ tròn nhẹ nhàng.\n"
                    "2. **ÁO SƠ MI KEM A0456**: công sở thanh lịch."
                ),
            },
            {"role": "user", "text": "mẫu đầu tiên đẹp quá, 50kg mặc size mấy"},
            {"role": "assistant", "text": "Với 50kg bạn mặc size 4 cho **ÁO KIỂU TRẮNG A0123** rất vừa ạ."},
        ]
        for buy_msg in ("mình muốn lấy", "mình muốn mua"):
            ctx = PipelineContext(original_message=buy_msg, session_id="s1", history=history)
            await RewriteWorker(_mock_llm()).run(ctx)
            self.assertEqual(ctx.conversation_intent, "order_confirm", msg=buy_msg)
            self.assertFalse(ctx.handoff_to_staff, msg=buy_msg)
            self.assertEqual(
                ctx.active_product_names,
                ["CHÂN VÁY MIDI Z02482", "ÁO KIỂU TRẮNG A0123"],
                msg=buy_msg,
            )
            await ResponseWorker(_mock_llm()).run(ctx)
            self.assertIn("1. **CHÂN VÁY MIDI Z02482**", ctx.reply)
            self.assertIn("2. **ÁO KIỂU TRẮNG A0123**", ctx.reply)
            self.assertIn("Size 4", ctx.reply)
            self.assertIn("Vâng, tôi muốn đặt 2 sản phẩm trên", ctx.quick_replies)

    async def test_order_confirm_flow_measurements_edit_and_final_handoff(self):
        history = [
            {"role": "user", "text": "cho xem set bộ từ 1 đến 2 triệu"},
            {
                "role": "assistant",
                "text": (
                    "Selene gợi ý bạn một số set bộ trong tầm giá từ 1 đến 2 triệu đồng:\n"
                    "1. **SET BỘ THIẾT KẾ SB0123**: chất liệu vải thô, kiểu dáng thanh lịch."
                ),
            },
            {"role": "user", "text": "bộ này đẹp nè"},
            {"role": "assistant", "text": "Dạ mẫu **SET BỘ THIẾT KẾ SB0123** rất tôn dáng ạ!"},
            {"role": "user", "text": "tìm áo phối với chân váy đen trong hình"},
            {
                "role": "assistant",
                "text": (
                    "Theo quan sát sơ lược, trang phục có sẵn của bạn là **chân váy tông đen dáng dài** "
                    "(đây chỉ là mô tả sơ lược theo quan sát).\n"
                    "1. **ÁO THIẾT KẾ SM01982**: phối cùng chân váy đen tạo vẻ thanh lịch."
                ),
            },
        ]

        # Step 1: customer wants to take items -> pre-handoff review, asks height/weight, does NOT handoff yet
        ctx1 = PipelineContext(
            original_message="lấy cái này với set trên kia cho tôi đi",
            session_id="s1",
            history=history,
        )
        await RewriteWorker(_mock_llm()).run(ctx1)
        self.assertEqual(ctx1.conversation_intent, "order_confirm")
        self.assertFalse(ctx1.handoff_to_staff)
        self.assertEqual(
            ctx1.active_product_names,
            ["SET BỘ THIẾT KẾ SB0123", "ÁO THIẾT KẾ SM01982"],
        )
        self.assertFalse(any("chân váy" in name.casefold() for name in ctx1.active_product_names))
        await ResponseWorker(_mock_llm()).run(ctx1)
        self.assertIn("1. **SET BỘ THIẾT KẾ SB0123**", ctx1.reply)
        self.assertIn("2. **ÁO THIẾT KẾ SM01982**", ctx1.reply)
        self.assertIn("chiều cao và cân nặng", ctx1.reply.lower())
        self.assertIn("Vâng, tôi muốn đặt 2 sản phẩm trên", ctx1.quick_replies)

        # Step 2: customer shares height & weight -> advises size, still waits for confirmation
        history2 = [*history, {"role": "user", "text": ctx1.original_message}, {"role": "assistant", "text": ctx1.reply}]
        ctx2 = PipelineContext(original_message="mình cao 1m58 nặng 52kg", session_id="s1", history=history2)
        await RewriteWorker(_mock_llm()).run(ctx2)
        self.assertEqual(ctx2.conversation_intent, "order_confirm")
        self.assertFalse(ctx2.handoff_to_staff)
        await ResponseWorker(_mock_llm()).run(ctx2)
        self.assertIn("Size 4", ctx2.reply)
        self.assertIn("Vâng, tôi muốn đặt 2 sản phẩm trên", ctx2.quick_replies)

        # Step 3: customer removes item 1 -> updates list to 1 item and updates confirm button to "1 sản phẩm"
        history3 = [*history2, {"role": "user", "text": ctx2.original_message}, {"role": "assistant", "text": ctx2.reply}]
        ctx3 = PipelineContext(original_message="bỏ mẫu 1 đi", session_id="s1", history=history3)
        await RewriteWorker(_mock_llm()).run(ctx3)
        self.assertEqual(ctx3.conversation_intent, "order_confirm")
        self.assertFalse(ctx3.handoff_to_staff)
        self.assertEqual(ctx3.active_product_names, ["ÁO THIẾT KẾ SM01982"])
        await ResponseWorker(_mock_llm()).run(ctx3)
        self.assertIn("Vâng, tôi muốn đặt 1 sản phẩm trên", ctx3.quick_replies)

        # Step 4: customer adds back SB0123 -> updates list back to 2 items
        history4 = [*history3, {"role": "user", "text": ctx3.original_message}, {"role": "assistant", "text": ctx3.reply}]
        ctx4 = PipelineContext(original_message="thêm lại mẫu SET BỘ THIẾT KẾ SB0123", session_id="s1", history=history4)
        await RewriteWorker(_mock_llm()).run(ctx4)
        self.assertEqual(ctx4.conversation_intent, "order_confirm")
        self.assertFalse(ctx4.handoff_to_staff)
        self.assertEqual(ctx4.active_product_names, ["ÁO THIẾT KẾ SM01982", "SET BỘ THIẾT KẾ SB0123"])
        await ResponseWorker(_mock_llm()).run(ctx4)
        self.assertIn("Vâng, tôi muốn đặt 2 sản phẩm trên", ctx4.quick_replies)

        # Step 5: customer confirms -> NOW handoff_to_staff is True!
        history5 = [*history4, {"role": "user", "text": ctx4.original_message}, {"role": "assistant", "text": ctx4.reply}]
        ctx5 = PipelineContext(original_message="Vâng, tôi muốn đặt 2 sản phẩm trên", session_id="s1", history=history5)
        await RewriteWorker(_mock_llm()).run(ctx5)
        self.assertTrue(ctx5.handoff_to_staff)
        self.assertEqual(ctx5.conversation_intent, "order_handoff")
        await ResponseWorker(_mock_llm()).run(ctx5)
        self.assertIn("nhân viên hỗ trợ Selene", ctx5.reply)
        self.assertIn("ÁO THIẾT KẾ SM01982", ctx5.reply)
        self.assertIn("SET BỘ THIẾT KẾ SB0123", ctx5.reply)
        self.assertIn("Size 4", ctx5.reply)


if __name__ == "__main__":
    unittest.main()

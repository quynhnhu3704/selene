import asyncio
import json
import logging

from app.clients.llm_client import LLMClient
from app.core.config import settings
from app.core.prompts import CHAT_SYSTEM_PROMPT
from app.schemas.context import PipelineContext, UserPreferenceProfile
from app.workers.base import BaseWorker

logger = logging.getLogger(__name__)

_QUICK_REPLY_OPTIONS: dict[str, list[str]] = {
    "occasion": ["Đi làm / Công sở", "Đi chơi / Cafe", "Dự tiệc", "Du lịch / Đi biển"],
    "style": ["Năng động trẻ trung", "Thanh lịch tối giản", "Nữ tính dịu dàng", "Cá tính"],
    "fit_length": ["Váy / Áo dáng ngắn", "Dáng midi / dài", "Phom ôm tôn dáng", "Phom suông / xòe"],
    "color": ["Tông sáng / Pastel", "Tông tối / Trung tính", "Họa tiết nổi bật"],
    "material": ["Chất thoáng mát (voan, cotton)", "Chất đứng phom (tweed, kaki)"],
    "budget": ["Dưới 500k", "500k - 1 triệu", "Trên 1 triệu"],
}


def _build_quick_replies(
    prefs: UserPreferenceProfile,
    is_vague_query: bool,
    conversation_intent: str,
) -> list[str]:
    if conversation_intent == "compare":
        return []
    if prefs.confidence_level not in ("empty", "low") and not is_vague_query:
        return []

    dims = prefs.missing_dimensions or ["occasion", "style", "fit_length", "color"]
    chips: list[str] = []
    for dim in dims[:2]:
        for option in _QUICK_REPLY_OPTIONS.get(dim, [])[:2]:
            if option not in chips:
                chips.append(option)
    return chips[:4]


def _build_contextual_quick_replies(ai_reply: str, retrieved_items: list) -> list[str]:
    reply_cf = (ai_reply or "").casefold()

    if any(kw in reply_cf for kw in ("phối cùng", "áo phối", "kết hợp", "mix đồ", "phối đồ")):
        return ["Có, gợi ý giúp mình", "Không cần đâu", "Xem mẫu khác nhé"]

    if any(kw in reply_cf for kw in ("chiều cao", "cân nặng", "số đo", "vòng eo", "chọn size")):
        return ["Để mình gửi số đo", "Tư vấn kỹ hơn mẫu này", "Xem mẫu khác nhé"]

    if len(retrieved_items or []) >= 2:
        return ["Mình thích mẫu này", "Cho mình xem mẫu khác", "Tư vấn chọn size giúp mình"]

    has_yes_no_offer = any(
        kw in reply_cf
        for kw in ("không ạ", "chưa ạ", "bạn có muốn", "gợi ý thêm", "muốn mình")
    )
    if retrieved_items or has_yes_no_offer:
        return ["Có, mình muốn xem", "Không, cảm ơn nhé", "Cho mình xem mẫu khác"]

    return []


def _format_fallback_reply(context: PipelineContext) -> str:
    if context.user_preferences.confidence_level in ("empty", "low") and context.is_vague_query:
        return (
            "Selene rất sẵn lòng tư vấn trang phục phù hợp nhất cho bạn! "
            "Bạn cho mình biết thêm bạn mặc dịp nào (đi làm, đi chơi, dự tiệc) và thích phong cách năng động hay thanh lịch, tông màu sáng hay tối nhé?"
        )

    if not context.retrieved_items:
        return (
            "Selene chưa tìm thấy sản phẩm phù hợp trong dữ liệu Qdrant. "
            "Bạn cho mình biết thêm loại trang phục hoặc phong cách bạn đang tìm nhé!"
        )

    lines = ["Selene tìm thấy một số sản phẩm phù hợp cho bạn:"]
    for item in context.retrieved_items[:5]:
        name = item.product_name or item.text or f"Sản phẩm {item.id}"
        price = item.discount_price or item.original_price
        price_str = f" - {int(price):,}đ".replace(",", ".") if price else ""
        category_str = f" ({item.category_name})" if item.category_name else ""
        lines.append(f"- {name}{category_str}{price_str}")
    return "\n".join(lines)


class ResponseWorker(BaseWorker):
    """Generates the final user-facing answer using LLM, Qdrant context, and personalization mode."""

    def __init__(self, llm_client: LLMClient) -> None:
        self.llm_client = llm_client

    async def run(self, context: PipelineContext) -> PipelineContext:
        prefs = context.user_preferences
        personalization_mode = (
            "personalized"
            if prefs.confidence_level in ("medium", "high")
            else "cold_start"
        )
        context.quick_replies = _build_quick_replies(
            prefs,
            context.is_vague_query,
            context.conversation_intent,
        )

        if not self.llm_client.is_configured():
            context.reply = _format_fallback_reply(context)
            context.source = "qdrant-fallback"
            return context

        active_names_cf = [name.casefold() for name in context.active_product_names if name]
        active_ids = set(context.active_product_ids)

        def _is_active_item(item) -> bool:
            if item.product_id and item.product_id in active_ids:
                return True
            if item.product_name:
                name_cf = item.product_name.casefold()
                return any(n in name_cf or name_cf in n for n in active_names_cf)
            return False

        retrieved_payload = [
            {
                "product_id": item.product_id,
                "product_name": item.product_name,
                "category": item.category_name,
                "price": item.discount_price or item.original_price,
                "sizes": item.payload.get("sizes"),
                "colors": item.payload.get("colors"),
                "length": item.payload.get("length"),
                "fit": item.payload.get("fit"),
                "styles": item.payload.get("styles"),
                "in_stock": item.payload.get("in_stock"),
                "is_active_in_conversation": _is_active_item(item),
                "description": (
                    item.description
                    or item.text
                    or item.payload.get("document")
                    or ""
                )[:500],
            }
            for item in context.retrieved_items
        ]
        user_payload = json.dumps(
            {
                "question": context.original_message,
                "conversation_intent": context.conversation_intent,
                "personalization_mode": personalization_mode,
                "is_vague_query": context.is_vague_query,
                "missing_dimensions": prefs.missing_dimensions,
                "active_products_in_conversation": context.active_product_names,
                "rewritten_query": context.rewritten_query,
                "rewritten_queries": context.rewritten_queries,
                "matched": context.matched,
                "qdrant_results": retrieved_payload,
            },
            ensure_ascii=False,
        )

        messages = [
            {
                "role": "assistant" if item["role"] in ("assistant", "bot", "model") else "user",
                "content": item["text"],
            }
            for item in context.history
        ]
        messages.append({"role": "user", "content": user_payload})

        system_prompt = CHAT_SYSTEM_PROMPT
        if context.conversation_intent == "compare":
            system_prompt = (
                f"{system_prompt}\n\n"
                "CHẾ ĐỘ SO SÁNH (QUAN TRỌNG):\n"
                "Khách hàng đang nhờ so sánh hoặc chọn giữa nhiều mẫu/màu trang phục (trong ảnh hoặc trong câu hỏi). "
                "Hãy thực hiện đúng các bước sau:\n"
                "- Nhận diện đầy đủ từng mẫu/màu theo thứ tự rõ ràng (ví dụ: Mẫu/Màu 1 bên trái, Mẫu/Màu 2 bên phải...).\n"
                "- Nêu **ưu điểm** và **nhược điểm (điểm cần cân nhắc) một cách tinh tế, khéo léo, lịch sự** cho từng mẫu/màu "
                "dựa trên đúng bối cảnh/dịp khách hỏi (ví dụ: đi biển, đi tiệc, khai trương, tôn da, độ nổi bật, sự thoải mái...).\n"
                "- Kết luận nhẹ nhàng, rõ ràng nên chọn mẫu/màu nào phù hợp nhất và lý do.\n"
                "- TUYỆT ĐỐI KHÔNG gợi ý thêm sản phẩm mới của cửa hàng."
            )
        elif context.images:
            system_prompt = (
                f"{system_prompt}\n\n"
                "Khách hàng có gửi kèm hình ảnh trang phục để hỏi shop có mẫu tương tự không. "
                "Hãy nhận xét ngắn gọn kiểu dáng, màu sắc của trang phục trong ảnh và đối chiếu với `qdrant_results` "
                "để gợi ý đầy đủ 5 sản phẩm giống nhất hoặc tương tự nhất đang có tại Selene (nếu `qdrant_results` có đủ 5 mẫu; "
                "nếu ít hơn thì gợi ý hết)."
            )

        if prefs.signal_summary:
            system_prompt = (
                f"{system_prompt}\n\n"
                "Hồ sơ sở thích khách hàng (dùng để cá nhân hóa tự nhiên, không tự bịa thêm và không nói lộ liễu kiểu soi lịch sử):\n"
                f"{prefs.signal_summary}"
            )
        elif context.user_memory:
            system_prompt = (
                f"{system_prompt}\n\n"
                "Ngữ cảnh khách hàng từ các cuộc trò chuyện trước "
                "(dùng để cá nhân hóa tư vấn về gu thời trang/ngân sách, không tự bịa đặt thêm thông tin; "
                "hạn chế tối đa và không tự ý nhắc lại cân nặng/chiều cao nếu khách không đề cập trong phiên hiện tại):\n"
                f"{context.user_memory}"
            )

        try:
            ai_reply = await asyncio.wait_for(
                self.llm_client.generate(
                    messages=messages,
                    system_prompt=system_prompt,
                    images=context.images or None,
                ),
                timeout=settings.response_timeout,
            )
            if ai_reply:
                context.reply = ai_reply
                context.source = settings.llm_provider.lower()
                # Đồng bộ danh sách products trả về với những sản phẩm AI thực sự nhắc tới trong câu trả lời
                if context.retrieved_items:
                    reply_lower = ai_reply.casefold()
                    mentioned = [
                        item
                        for item in context.retrieved_items
                        if (item.product_name and item.product_name.casefold() in reply_lower)
                        or (item.product_id and item.product_id.casefold() in reply_lower)
                    ]
                    if mentioned or context.images:
                        context.retrieved_items = mentioned
                if not context.quick_replies:
                    context.quick_replies = _build_contextual_quick_replies(
                        ai_reply, context.retrieved_items
                    )
                return context
        except Exception as exc:
            logger.error("ResponseWorker LLM error: %r", exc)

        context.reply = _format_fallback_reply(context)
        context.source = "qdrant-fallback"
        return context

import asyncio
import json
import logging
import re
import unicodedata

from app.clients.llm_client import LLMClient
from app.core.config import settings
from app.core.prompts import CHAT_SYSTEM_PROMPT
from app.schemas.context import PipelineContext, UserPreferenceProfile
from app.workers.base import BaseWorker

logger = logging.getLogger(__name__)

_QUICK_REPLY_TAG_RE = re.compile(
    r"<<QUICK_REPLIES>>\s*(.*?)\s*<</QUICK_REPLIES>>",
    flags=re.IGNORECASE | re.DOTALL,
)
_UNCLOSED_QUICK_REPLY_TAG_RE = re.compile(
    r"<<QUICK_REPLIES>>[\s\S]*$",
    flags=re.IGNORECASE,
)
_MEASUREMENT_PREMISE_RE = re.compile(
    r"^\s*(?:với|theo|dựa trên|dựa vào)?\s*(?:chiều cao|cân nặng|số đo|thông số)[^,?]*,\s*",
    flags=re.IGNORECASE,
)
_SKU_TOKEN_RE = re.compile(r"\b[A-Za-z]{1,4}\d{2,6}\b")
_MARKDOWN_STRIP_RE = re.compile(r"[*_`]+")
_SINGLE_PRODUCT_ONLY_QUICK_REPLY_RE = re.compile(
    r"(?:tư\s*vấn|chọn|hỏi|xem|bảng|mặc)\s*(?:lại\s*)?(?:chọn\s*)?size"
    r"|\bsize\s*(?:nào|phù\s*hợp|giúp)|\bsố\s*đo\b"
    r"|chốt\s*(?:đơn|mẫu|luôn|ngay)|lên\s*đơn|đặt\s*(?:hàng|mua|luôn|ngay)"
    r"|mua\s*(?:ngay|luôn|mẫu\s*này)|thêm\s*vào\s*giỏ|thanh\s*toán"
    r"|phụ\s*kiện|phối\s*(?:đồ|cùng|kèm)|mix\s*đồ|cách\s*phối",
    flags=re.IGNORECASE,
)

ACCESSORY_QUICK_REPLY = "Gợi ý phụ kiện đi kèm"
ORDER_QUICK_REPLY = "Lên đơn mẫu này"
_ACCESSORY_CHIP_RE = re.compile(r"phụ\s*kiện", re.IGNORECASE)
_ORDER_CHIP_RE = re.compile(
    r"(?:lên\s*đơn|chốt\s*(?:đơn|mẫu)|đặt\s*(?:hàng|mua)|mua\s*(?:ngay|luôn))",
    re.IGNORECASE,
)
_ACCESSORY_ADVICE_ITEM_RE = re.compile(
    r"(?:trang\s*sức|khuyên\s*tai|dây\s*chuyền|vòng\s*tay|giày|sandal|túi\s*xách|clutch|\bnón\b|\bmũ\b|mắt\s*kính|kính\s*mát)",
    re.IGNORECASE,
)


def _is_accessory_advice_reply(text: str) -> bool:
    """Return True when the AI reply is already providing multi-category accessory recommendations."""
    if not text or not _ACCESSORY_CHIP_RE.search(text):
        return False
    distinct_items = {m.group(0).casefold() for m in _ACCESSORY_ADVICE_ITEM_RE.finditer(text)}
    return len(distinct_items) >= 2


def _insert_chip_before_other(chips: list[str], label: str) -> list[str]:
    result = [chip for chip in chips if isinstance(chip, str)]
    if len(result) >= 4:
        drop_idx = next(
            (i for i in range(len(result) - 1, -1, -1) if "mẫu khác" not in result[i].casefold()),
            len(result) - 1,
        )
        result.pop(drop_idx)

    other_idx = next(
        (i for i, chip in enumerate(result) if "mẫu khác" in chip.casefold()),
        None,
    )
    if other_idx is not None:
        result.insert(other_idx, label)
    else:
        result.append(label)
    return result[:4]


def _ensure_single_product_accessory_quick_reply(
    chips: list[str],
    product_count: int,
    ai_reply: str = "",
    is_accessory_request: bool = False,
) -> list[str]:
    """Ensure 'Gợi ý phụ kiện đi kèm' is present when focused on 1 product, and 'Lên đơn mẫu này' on accessory turns."""
    if is_accessory_request:
        filtered = [chip for chip in chips if isinstance(chip, str) and not _ACCESSORY_CHIP_RE.search(chip)]
        if any(_ORDER_CHIP_RE.search(chip) for chip in filtered):
            return filtered
        return _insert_chip_before_other(filtered, ORDER_QUICK_REPLY)
    if product_count != 1 or _is_accessory_advice_reply(ai_reply):
        return chips
    if any(isinstance(chip, str) and _ACCESSORY_CHIP_RE.search(chip) for chip in chips):
        return chips
    return _insert_chip_before_other(chips, ACCESSORY_QUICK_REPLY)


def _filter_multi_product_quick_replies(chips: list[str], product_count: int) -> list[str]:
    """Strip single-product actions (size, checkout, accessories/pairing) when advising 2+ products."""
    if product_count < 2:
        return chips
    return [
        chip
        for chip in chips
        if isinstance(chip, str) and not _SINGLE_PRODUCT_ONLY_QUICK_REPLY_RE.search(chip)
    ]


def _normalize_match_text(text: str) -> str:
    normalized = unicodedata.normalize("NFC", text or "").replace("\u00a0", " ")
    normalized = _MARKDOWN_STRIP_RE.sub("", normalized)
    return " ".join(normalized.split()).casefold()


def _extract_sku_tokens(text: str) -> set[str]:
    return {m.casefold() for m in _SKU_TOKEN_RE.findall(text or "")}


def _item_mentioned_in_reply(item, normalized_reply: str, reply_skus: set[str]) -> bool:
    if item.product_name:
        norm_name = _normalize_match_text(item.product_name)
        if norm_name and norm_name in normalized_reply:
            return True
    if item.product_id:
        norm_id = _normalize_match_text(str(item.product_id))
        if norm_id and norm_id in normalized_reply:
            return True
    item_skus = _extract_sku_tokens(item.product_name or "")
    payload_sku = (item.payload or {}).get("sku") if isinstance(item.payload, dict) else None
    if payload_sku:
        item_skus.update(_extract_sku_tokens(str(payload_sku)))
    return bool(item_skus and reply_skus.intersection(item_skus))

_QUICK_REPLY_OPTIONS: dict[str, list[str]] = {
    "category": ["Set đồ", "Váy / Đầm", "Áo", "Quần"],
    "occasion": ["Đi làm / Công sở", "Đi chơi / Cafe", "Dự tiệc", "Du lịch / Đi biển"],
    "style": ["Năng động trẻ trung", "Thanh lịch tối giản", "Nữ tính dịu dàng", "Cá tính"],
    "fit_length": ["Váy / Áo dáng ngắn", "Dáng midi / dài", "Phom ôm tôn dáng", "Phom suông / xòe"],
    "color": ["Tông sáng / Pastel", "Tông tối / Trung tính", "Họa tiết nổi bật"],
    "material": ["Chất thoáng mát (voan, cotton)", "Chất đứng phom (tweed, kaki)"],
    "budget": ["Dưới 500k", "500k - 1 triệu", "Trên 1 triệu"],
}

_CATEGORY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?<!\w)(?:set\s*đồ|bộ\s*đồ|set)(?!\w)", re.IGNORECASE), "Set đồ"),
    (re.compile(r"(?<!\w)chân\s*váy(?!\w)", re.IGNORECASE), "Chân váy"),
    (re.compile(r"(?<!\w)(?:váy\s*đầm|váy\s*liền|đầm)(?!\w)", re.IGNORECASE), "Váy / Đầm"),
    (re.compile(r"(?<!chân\s)(?<!\w)váy(?!\w)", re.IGNORECASE), "Váy / Đầm"),
    (re.compile(r"(?<!\w)(?:áo\s*khoác|blazer)(?!\w)", re.IGNORECASE), "Áo khoác"),
    (re.compile(r"(?<!\w)áo\s*sơ\s*mi(?!\w)", re.IGNORECASE), "Áo sơ mi"),
    (re.compile(r"(?<!\w)áo\s*thun(?!\w)", re.IGNORECASE), "Áo thun"),
    (re.compile(r"(?<!\w)quần(?!\w)", re.IGNORECASE), "Quần"),
    (re.compile(r"(?<!\w)áo(?!\s*(?:khoác|sơ\s*mi|thun)\b)(?!\w)", re.IGNORECASE), "Áo"),
    (re.compile(r"(?<!\w)jumpsuit(?!\w)", re.IGNORECASE), "Jumpsuit"),
]

_OCCASION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"đi làm|công sở|văn phòng", re.IGNORECASE), "Đi làm / Công sở"),
    (re.compile(r"đi chơi|cafe|dạo phố|hẹn hò", re.IGNORECASE), "Đi chơi / Cafe"),
    (re.compile(r"dự tiệc|đi tiệc|tiệc cưới|đám cưới|sự kiện", re.IGNORECASE), "Dự tiệc"),
    (re.compile(r"du lịch|đi biển", re.IGNORECASE), "Du lịch / Đi biển"),
    (re.compile(r"đi học", re.IGNORECASE), "Đi học"),
    (re.compile(r"hằng ngày|hàng ngày|thường ngày|ở nhà", re.IGNORECASE), "Mặc hằng ngày"),
]

_STYLE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"năng động|trẻ trung", re.IGNORECASE), "Năng động trẻ trung"),
    (re.compile(r"thanh lịch|tối giản|nhẹ nhàng|basic", re.IGNORECASE), "Thanh lịch tối giản"),
    (re.compile(r"nữ tính|dịu dàng|bánh bèo|tiểu thư", re.IGNORECASE), "Nữ tính dịu dàng"),
    (re.compile(r"cá tính|streetwear", re.IGNORECASE), "Cá tính"),
    (re.compile(r"sang trọng|quyến rũ|trưởng thành", re.IGNORECASE), "Sang trọng"),
]

_LENGTH_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"dáng ngắn|ngắn trên gối|váy ngắn|chân váy ngắn|(?<!\w)ngắn(?!\w)", re.IGNORECASE), "Dáng ngắn"),
    (re.compile(r"dáng dài|(?<!\w)midi(?!\w)|(?<!\w)maxi(?!\w)|qua gối|(?<!\w)dài(?!\w)", re.IGNORECASE), "Dáng dài / Midi"),
]

_FIT_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?:phom|form|dáng)?\s*ôm(?:\s*tôn dáng|\s*sát|\s*vừa)?", re.IGNORECASE), "Phom ôm tôn dáng"),
    (re.compile(r"(?:phom|form|dáng)?\s*(?:suông|rộng|oversize|thoải mái)", re.IGNORECASE), "Phom suông thoải mái"),
    (re.compile(r"(?:phom|form|dáng)?\s*(?:xòe|bồng xòe|chữ a)", re.IGNORECASE), "Phom xòe / Chữ A"),
]

_COLOR_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"tông sáng|màu sáng|pastel", re.IGNORECASE), "Tông sáng / Pastel"),
    (re.compile(r"tông tối|màu tối|trung tính|đen|trắng|(?<!\w)be(?!\w)", re.IGNORECASE), "Tông tối / Trung tính"),
    (re.compile(r"nổi bật|họa tiết|màu nổi", re.IGNORECASE), "Màu nổi bật / Họa tiết"),
]


def _sanitize_quick_replies(items: list) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in items:
        if not isinstance(raw, str):
            continue
        cleaned = re.sub(r"^[\-\*•\s\"']+|[\s\"']+$", "", raw).strip()
        if not cleaned or len(cleaned) > 48:
            continue
        key = cleaned.casefold()
        if key not in seen:
            seen.add(key)
            result.append(cleaned)
        if len(result) >= 4:
            break
    return result


def _extract_quick_replies_from_reply(raw_reply: str) -> tuple[str, list[str] | None]:
    """Extract and strip trailing <<QUICK_REPLIES>>[...]<</QUICK_REPLIES>> from an LLM reply."""
    text = (raw_reply or "").strip()
    if not text:
        return "", None

    match = _QUICK_REPLY_TAG_RE.search(text)
    if match:
        clean_reply = (text[: match.start()] + text[match.end() :]).strip()
        clean_reply = _UNCLOSED_QUICK_REPLY_TAG_RE.sub("", clean_reply).strip()
        payload = match.group(1).strip()
        parsed: list | None = None
        try:
            data = json.loads(payload)
            if isinstance(data, list):
                parsed = data
        except Exception:
            quoted = re.findall(r'"([^"]+)"|\'([^\']+)\'', payload)
            if quoted:
                parsed = [a or b for a, b in quoted]
            elif payload.replace(" ", "") == "[]":
                parsed = []

        if parsed is not None:
            return clean_reply, _sanitize_quick_replies(parsed)
        return clean_reply, None

    if _UNCLOSED_QUICK_REPLY_TAG_RE.search(text):
        clean_reply = _UNCLOSED_QUICK_REPLY_TAG_RE.sub("", text).strip()
        return clean_reply, None

    return text, None


def _extract_focus_question(ai_reply: str) -> str:
    """Return the final question (or last line) of the AI reply, stripping leading measurement premises."""
    text = (ai_reply or "").strip()
    if not text:
        return ""

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    sentences: list[str] = []
    for line in lines:
        parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", line) if p.strip()]
        sentences.extend(parts or [line])

    question_sentences = [s for s in sentences if "?" in s]
    focus = question_sentences[-1] if question_sentences else (sentences[-1] if sentences else text)
    stripped = _MEASUREMENT_PREMISE_RE.sub("", focus).strip()
    return stripped or focus


def _match_ordered_options(text: str, patterns: list[tuple[re.Pattern[str], str]]) -> list[str]:
    matches: list[tuple[int, str]] = []
    seen: set[str] = set()
    for pattern, label in patterns:
        m = pattern.search(text)
        if m and label not in seen:
            seen.add(label)
            matches.append((m.start(), label))
    matches.sort(key=lambda item: item[0])
    return [label for _, label in matches]


def _build_quick_replies(
    prefs: UserPreferenceProfile,
    is_vague_query: bool,
    conversation_intent: str,
) -> list[str]:
    if conversation_intent in ("compare", "chitchat"):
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


def _build_contextual_quick_replies(
    ai_reply: str,
    retrieved_items: list,
    conversation_intent: str = "new_search",
    is_accessory_request: bool = False,
) -> list[str]:
    if conversation_intent in ("compare", "chitchat"):
        return []
    if is_accessory_request:
        return ["Tư vấn chọn size mẫu này", ORDER_QUICK_REPLY, "Xem mẫu khác nhé"]

    focus = _extract_focus_question(ai_reply)
    if not focus:
        return []
    focus_cf = focus.casefold()

    # 1. Đề xuất phối đồ / kết hợp trang phục
    if any(kw in focus_cf for kw in ("phối cùng", "áo phối", "kết hợp", "mix đồ", "phối đồ", "mặc cùng")):
        return ["Có, gợi ý giúp mình", "Không cần đâu", "Xem mẫu khác nhé"]

    # 2. Phân tích đúng tiêu chí mà câu hỏi cuối cùng đang hỏi (tránh lan man sang tiêu chí khác)
    dimension_matches: list[tuple[str, list[str]]] = []

    cat_opts = _match_ordered_options(focus, _CATEGORY_PATTERNS)
    asks_category = any(
        kw in focus_cf
        for kw in ("loại trang phục", "món đồ nào", "kiểu đồ nào", "thích mặc gì", "tìm món gì", "đồ gì")
    )
    if len(cat_opts) >= 2:
        dimension_matches.append(("category", cat_opts[:4]))
    elif asks_category:
        dimension_matches.append(("category", _QUICK_REPLY_OPTIONS["category"]))

    occ_opts = _match_ordered_options(focus, _OCCASION_PATTERNS)
    asks_occasion = any(kw in focus_cf for kw in ("dịp nào", "mục đích", "mặc đi đâu", "hoàn cảnh"))
    if len(occ_opts) >= 2:
        dimension_matches.append(("occasion", occ_opts[:4]))
    elif asks_occasion:
        dimension_matches.append(("occasion", occ_opts or _QUICK_REPLY_OPTIONS["occasion"]))

    style_opts = _match_ordered_options(focus, _STYLE_PATTERNS)
    asks_style = any(kw in focus_cf for kw in ("phong cách", "gu nào", "gu thời trang", "gu ăn mặc", "style nào"))
    if len(style_opts) >= 2:
        dimension_matches.append(("style", style_opts[:4]))
    elif asks_style:
        dimension_matches.append(("style", style_opts or _QUICK_REPLY_OPTIONS["style"]))

    length_opts = _match_ordered_options(focus, _LENGTH_PATTERNS)
    fit_opts = _match_ordered_options(focus, _FIT_PATTERNS)
    asks_fit = any(kw in focus_cf for kw in ("phom dáng", "form dáng", "độ dài", "kiểu dáng nào"))
    if len(length_opts) >= 2 and not fit_opts:
        dimension_matches.append(("fit_length", [*length_opts, "Xem cả hai"]))
    elif len(fit_opts) >= 2 and not length_opts:
        dimension_matches.append(("fit_length", [*fit_opts[:3], "Xem cả hai"][:4]))
    elif length_opts and fit_opts:
        dimension_matches.append(("fit_length", [*fit_opts[:2], *length_opts[:2]][:4]))
    elif asks_fit:
        dimension_matches.append(("fit_length", _QUICK_REPLY_OPTIONS["fit_length"]))

    color_opts = _match_ordered_options(focus, _COLOR_PATTERNS)
    asks_color = any(kw in focus_cf for kw in ("màu gì", "màu nào", "tông màu", "màu sắc"))
    if len(color_opts) >= 2:
        dimension_matches.append(("color", color_opts[:4]))
    elif asks_color:
        dimension_matches.append(("color", _QUICK_REPLY_OPTIONS["color"]))

    if any(kw in focus_cf for kw in ("chất liệu", "chất vải")) or (
        "thoáng mát" in focus_cf and "đứng phom" in focus_cf
    ):
        dimension_matches.append(("material", _QUICK_REPLY_OPTIONS["material"]))

    if any(kw in focus_cf for kw in ("ngân sách", "tầm giá", "mức giá", "khoảng giá", "bao nhiêu tiền")):
        dimension_matches.append(("budget", _QUICK_REPLY_OPTIONS["budget"]))

    if dimension_matches:
        if len(dimension_matches) == 1:
            return dimension_matches[0][1][:4]
        combined: list[str] = []
        for _, opts in dimension_matches[:2]:
            for opt in opts[:2]:
                if opt not in combined:
                    combined.append(opt)
        return combined[:4]

    # 3. Hỏi số đo / chiều cao / cân nặng để chọn size (chỉ khi thực sự đang hỏi xin số đo cho 1 sản phẩm)
    product_count = len(retrieved_items or [])
    has_measurement_term = any(
        kw in focus_cf
        for kw in ("chiều cao", "cân nặng", "số đo", "vòng eo", "vòng ngực", "vòng hông", "chọn size", "tư vấn size")
    )
    asks_for_measurement = any(
        kw in focus_cf
        for kw in (
            "cho mình biết",
            "cho mình xin",
            "cho shop",
            "chia sẻ",
            "cung cấp",
            "gửi thêm",
            "nhắn thêm",
            "hỏi thêm",
            "cao bao nhiêu",
            "nặng bao nhiêu",
            "bao nhiêu kg",
        )
    ) or ("?" in focus and any(kw in focus_cf for kw in ("chọn size", "tư vấn size", "số đo")))
    if has_measurement_term and asks_for_measurement:
        if product_count == 1:
            return ["Để mình gửi số đo", "Tư vấn kỹ hơn mẫu này", ACCESSORY_QUICK_REPLY, "Xem mẫu khác nhé"]
        if product_count == 0:
            return []

    # 4. Đang gợi ý danh sách sản phẩm (2+ sản phẩm: không gợi ý tư vấn size, chốt đơn, phụ kiện)
    if product_count >= 2:
        if "so sánh" in (ai_reply or "").casefold():
            return ["Lọc theo tầm giá", "Xem mẫu khác nhé"]
        return ["So sánh các mẫu trên", "Lọc theo tầm giá", "Xem mẫu khác nhé"]

    # 5. Câu đề nghị Có / Không hoặc tư vấn tập trung 1 sản phẩm
    has_yes_no_offer = any(
        kw in focus_cf
        for kw in ("không ạ", "chưa ạ", "bạn có muốn", "gợi ý thêm", "muốn mình", "xem thêm")
    )
    if product_count == 1 and not _is_accessory_advice_reply(ai_reply):
        if has_yes_no_offer:
            return ["Có, mình muốn xem", ACCESSORY_QUICK_REPLY, "Cho mình xem mẫu khác"]
        return ["Tư vấn chọn size mẫu này", ACCESSORY_QUICK_REPLY, "Xem mẫu khác nhé"]
    if retrieved_items or has_yes_no_offer:
        return ["Có, mình muốn xem", "Không, cảm ơn nhé", "Cho mình xem mẫu khác"]

    return []


def _format_fallback_reply(context: PipelineContext) -> str:
    if context.conversation_intent == "chitchat":
        lowered = (context.original_message or "").strip().casefold()
        if re.match(
            r"^(?:xin\s*chào|chào(?:\s*(?:shop|bạn|selene|ad|em|anh|chị))?|\bhi\b|\bhello\b|\bhey\b|\balo\b|shop\s*ơi|selene\s*ơi|ad\s*ơi)\b",
            lowered,
        ):
            return "Chào bạn! Selene rất vui được trò chuyện cùng bạn. Nếu bạn cần hỗ trợ gì cứ nhắn cho mình nhé! ✨"
        return "Dạ vâng, cảm ơn bạn đã trò chuyện cùng Selene nhé! Khi nào bạn cần hỗ trợ thêm cứ nhắn cho mình bất cứ lúc nào ạ. ✨"

    if context.is_accessory_request:
        target_name = (
            context.active_product_names[0]
            if context.active_product_names
            else (
                context.retrieved_items[0].product_name
                if context.retrieved_items and context.retrieved_items[0].product_name
                else "trang phục này"
            )
        )
        return (
            f"Để tổng thể với **{target_name}** hài hòa và nổi bật hơn, Selene gợi ý bạn phối cùng các phụ kiện sau nhé:\n"
            "- **Trang sức**: Khuyên tai dáng mảnh hoặc ngọc trai nhỏ, kết hợp dây chuyền mảnh tông vàng nhạt/bạc để tạo điểm nhấn tinh tế ở phần cổ.\n"
            "- **Giày / Dép**: Sandal quai mảnh hoặc giày cao gót mũi nhọn tông nude/trắng/đen giúp tôn dáng và kéo dài đôi chân; nếu muốn trẻ trung năng động có thể chọn loafer hoặc sneaker trắng.\n"
            "- **Túi xách**: Túi kẹp nách hoặc túi mini phom cứng tông trung tính (kem, be, đen) để cân bằng tổng thể.\n"
            "- **Nón / Mũ**: Nón cói vành vừa khi đi chơi/du lịch ngoài trời, hoặc mũ beret thanh lịch khi dạo phố.\n"
            "- **Mắt kính**: Kính mát gọng mảnh hoặc dáng mắt mèo tông nâu trà/đen giúp set đồ thêm thời thượng."
        )

    if context.category_exhausted and context.active_category_label:
        cat_lower = context.active_category_label.lower()
        alt_suggestions = [
            label
            for key, label in (
                ("set_bo", "set bộ"),
                ("dam", "váy đầm"),
                ("ao", "áo sơ mi"),
                ("chan_vay", "chân váy"),
            )
            if key != context.active_category
        ][:3]
        alt_text = ", ".join(alt_suggestions[:-1]) + f" hoặc {alt_suggestions[-1]}"
        return (
            f"Hiện tại Selene đã giới thiệu hết các mẫu {cat_lower} đang có sẵn rồi ạ. "
            f"Bạn có muốn xem chi tiết hơn một mẫu ở trên, "
            f"hay chuyển sang dòng sản phẩm khác như {alt_text} không ạ?"
        )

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

        if not self.llm_client.is_configured():
            context.reply = _format_fallback_reply(context)
            context.source = "qdrant-fallback"
            if context.is_accessory_request:
                context.retrieved_items = []
            context.quick_replies = _ensure_single_product_accessory_quick_reply(
                _build_contextual_quick_replies(
                    context.reply,
                    context.retrieved_items,
                    context.conversation_intent,
                    is_accessory_request=context.is_accessory_request,
                ),
                len(context.retrieved_items),
                ai_reply=context.reply,
                is_accessory_request=context.is_accessory_request,
            )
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
                "active_category": context.active_category_label or None,
                "category_exhausted": context.category_exhausted,
                "excluded_products": context.excluded_product_names,
                "personalization_mode": personalization_mode,
                "is_vague_query": context.is_vague_query,
                "is_accessory_request": context.is_accessory_request,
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
        elif context.conversation_intent == "chitchat":
            system_prompt = (
                f"{system_prompt}\n\n"
                "CHẾ ĐỘ TRÒ CHUYỆN BÌNH THƯỜNG (QUAN TRỌNG):\n"
                "Tin nhắn hiện tại của khách hàng KHÔNG mang tính chất tư vấn hay tìm kiếm sản phẩm "
                "(chào hỏi, cảm ơn, từ chối/kết thúc tư vấn, xác nhận ngắn hoặc trò chuyện bình thường).\n"
                "- Hãy trả lời tự nhiên, lịch sự, thân thiện và ngắn gọn đúng như một cuộc trò chuyện bình thường.\n"
                "- TUYỆT ĐỐI KHÔNG gợi ý, liệt kê hay nhắc ép bất kỳ sản phẩm nào của cửa hàng.\n"
                "- KHÔNG hỏi thêm các câu hỏi khảo sát gu thời trang.\n"
                "- Dòng cuối cùng BẮT BUỘC trả về `<<QUICK_REPLIES>>[]<</QUICK_REPLIES>>`."
            )
        elif context.is_accessory_request:
            system_prompt = (
                f"{system_prompt}\n\n"
                "CHẾ ĐỘ TƯ VẤN PHỤ KIỆN ĐI KÈM (QUAN TRỌNG):\n"
                "Khách hàng đang muốn được gợi ý phụ kiện đi kèm phù hợp với trang phục đang tư vấn "
                "(dựa theo `active_products_in_conversation` và `qdrant_results`). Hãy đóng vai stylist riêng của Selene:\n"
                "- Mở đầu nhắc lại tự nhiên đúng tên trang phục đang tư vấn (in đậm `**TÊN SẢN PHẨM**` nếu có) để nối mạch hội thoại.\n"
                "- Gợi ý 4–5 nhóm phụ kiện hài hòa với kiểu dáng, màu sắc, chất liệu và dịp mặc của bộ trang phục đó:\n"
                "  * **Trang sức**: khuyên tai, dây chuyền, vòng tay, nhẫn (chọn kiểu dáng & tông vàng/bạc/ngọc trai hợp cổ áo/độ nổi bật).\n"
                "  * **Giày / Dép**: giày cao gót, sandal quai mảnh, loafer, boots hoặc sneaker (nêu rõ kiểu dáng & màu sắc phù hợp).\n"
                "  * **Túi xách**: clutch, túi kẹp nách, túi mini hoặc tote (phom dáng & tông màu phối hợp).\n"
                "  * **Nón / Mũ**: nón cói, mũ beret, mũ bucket hoặc lưỡi trai (gợi ý kèm hoàn cảnh nên đội để tổng thể không bị rối).\n"
                "  * **Mắt kính**: kính mắt mèo, gọng mảnh, gọng vuông/oval (tông gọng/tròng phù hợp phong cách bộ đồ).\n"
                "- Trình bày bằng các gạch đầu dòng ngắn gọn, giải thích ngắn vì sao món phụ kiện đó tôn lên bộ trang phục.\n"
                "- TUYỆT ĐỐI KHÔNG gợi ý thêm sản phẩm quần áo mới của cửa hàng.\n"
                "- Trong `<<QUICK_REPLIES>>`, KHÔNG lặp lại nút `\"Gợi ý phụ kiện đi kèm\"`; hãy gợi ý bước tiếp theo như `[\"Tư vấn chọn size mẫu này\", \"Lên đơn mẫu này\", \"Xem mẫu khác nhé\"]`."
            )
        elif context.images:
            system_prompt = (
                f"{system_prompt}\n\n"
                "Khách hàng có gửi kèm hình ảnh trang phục để hỏi shop có mẫu tương tự không. "
                "Hãy nhận xét ngắn gọn kiểu dáng, màu sắc của trang phục trong ảnh và đối chiếu với `qdrant_results` "
                "để gợi ý đầy đủ 5 sản phẩm giống nhất hoặc tương tự nhất đang có tại Selene (nếu `qdrant_results` có đủ 5 mẫu; "
                "nếu ít hơn thì gợi ý hết)."
            )
        elif context.category_exhausted and context.active_category_label:
            cat_lower = context.active_category_label.lower()
            system_prompt = (
                f"{system_prompt}\n\n"
                f"LƯU Ý NGỮ CẢNH BẮT BUỘC: Khách hàng vừa hỏi xem thêm mẫu {cat_lower} khác, "
                f"nhưng hiện tại Selene KHÔNG còn thêm mẫu {cat_lower} nào khác ngoài các mẫu đã giới thiệu ở lượt trước. "
                f"Hãy nói rõ ràng, thân thiện rằng hiện shop chỉ có các mẫu {cat_lower} ở trên thôi, "
                f"TUYỆT ĐỐI KHÔNG tự ý liệt kê loại sản phẩm khác (như set bộ/váy/áo khác) như thể đó là {cat_lower}, "
                f"rồi khéo léo hỏi khách có muốn xem kỹ hơn một mẫu {cat_lower} ở trên hay muốn đổi sang tham khảo dòng sản phẩm khác không."
            )
        elif (
            context.conversation_intent == "alternative"
            and context.active_category_label
            and context.retrieved_items
        ):
            cat_lower = context.active_category_label.lower()
            system_prompt = (
                f"{system_prompt}\n\n"
                f"LƯU Ý NGỮ CẢNH BẮT BUỘC: Khách hàng đang muốn xem các mẫu {cat_lower} khác nối tiếp lượt trước. "
                f"Hãy mở đầu nối mạch đúng loại trang phục (vd: 'Selene gợi ý thêm cho bạn một số mẫu {cat_lower} khác:') "
                f"và CHỈ giới thiệu các mẫu có trong `qdrant_results`, KHÔNG lặp lại các mẫu trong `excluded_products`."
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
                clean_reply, llm_quick_replies = _extract_quick_replies_from_reply(ai_reply)
                if clean_reply:
                    context.reply = clean_reply
                    context.source = settings.llm_provider.lower()
                    # Đồng bộ danh sách products trả về với những sản phẩm AI thực sự nhắc tới trong câu trả lời
                    if context.conversation_intent in ("compare", "chitchat") or context.is_accessory_request:
                        context.retrieved_items = []
                    elif context.retrieved_items:
                        normalized_reply = _normalize_match_text(clean_reply)
                        reply_skus = _extract_sku_tokens(clean_reply)
                        mentioned = [
                            item
                            for item in context.retrieved_items
                            if _item_mentioned_in_reply(item, normalized_reply, reply_skus)
                        ]
                        context.retrieved_items = mentioned
                    if context.conversation_intent in ("compare", "chitchat"):
                        context.quick_replies = []
                    elif llm_quick_replies is not None:
                        context.quick_replies = _ensure_single_product_accessory_quick_reply(
                            _filter_multi_product_quick_replies(
                                llm_quick_replies,
                                len(context.retrieved_items),
                            ),
                            len(context.retrieved_items),
                            ai_reply=clean_reply,
                            is_accessory_request=context.is_accessory_request,
                        )
                    else:
                        context.quick_replies = _ensure_single_product_accessory_quick_reply(
                            _filter_multi_product_quick_replies(
                                _build_contextual_quick_replies(
                                    clean_reply,
                                    context.retrieved_items,
                                    context.conversation_intent,
                                    is_accessory_request=context.is_accessory_request,
                                ),
                                len(context.retrieved_items),
                            ),
                            len(context.retrieved_items),
                            ai_reply=clean_reply,
                            is_accessory_request=context.is_accessory_request,
                        )
                    return context
        except Exception as exc:
            logger.error("ResponseWorker LLM error: %r", exc)

        context.reply = _format_fallback_reply(context)
        context.source = "qdrant-fallback"
        if context.is_accessory_request:
            context.retrieved_items = []
        context.quick_replies = _ensure_single_product_accessory_quick_reply(
            _build_contextual_quick_replies(
                context.reply,
                context.retrieved_items,
                context.conversation_intent,
                is_accessory_request=context.is_accessory_request,
            ),
            len(context.retrieved_items),
            ai_reply=context.reply,
            is_accessory_request=context.is_accessory_request,
        )
        return context

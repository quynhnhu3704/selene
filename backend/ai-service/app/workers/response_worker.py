import asyncio
from datetime import date
import json
import logging
import re
import unicodedata

from app.clients.llm_client import LLMClient
from app.core.config import settings
from app.core.prompts import CHAT_SYSTEM_PROMPT
from app.schemas.context import PipelineContext, UserPreferenceProfile
from app.workers.base import BaseWorker
from app.workers.rewrite_worker import (
    _extract_alternative_usage_labels,
    _extract_usage_labels,
    _extract_user_measurements,
    _extract_user_usage_context,
    _is_non_product_label,
    extract_all_categories,
)

logger = logging.getLogger(__name__)

_QUICK_REPLY_TAG_RE = re.compile(
    r"<<QUICK_REPLIES>>\s*(.*?)\s*<</QUICK_REPLIES>>",
    flags=re.IGNORECASE | re.DOTALL,
)
_UNCLOSED_QUICK_REPLY_TAG_RE = re.compile(
    r"<<QUICK_REPLIES>>[\s\S]*$",
    flags=re.IGNORECASE,
)
_HANDOFF_TAG_RE = re.compile(
    r"<<HANDOFF_TO_STAFF>>",
    flags=re.IGNORECASE,
)
_UNCOVERED_POLICY_OR_STAFF_RE = re.compile(
    r"(?:phí\s*ship|tiền\s*ship|ship\s*bao\s*nhiêu|giao\s*hàng\s*(?:mất|bao\s*lâu)|"
    r"bảo\s*hành|địa\s*chỉ\s*shop|cửa\s*hàng\s*ở\s*đâu|giờ\s*mở\s*cửa|mấy\s*giờ\s*(?:mở|đóng)\s*cửa|"
    r"(?:kiểm\s*tra|tra\s*cứu|xem\s*lại)\s*đơn(?:\s*hàng)?|"
    r"(?:gặp|chuyển|nói\s*chuyện\s*với|liên\s*hệ)\s*(?:nhân\s*viên|tư\s*vấn\s*viên|cskh|hỗ\s*trợ))",
    flags=re.IGNORECASE,
)
_MEASUREMENT_PREMISE_RE = re.compile(
    r"^\s*(?:với|theo|dựa trên|dựa vào)?\s*(?:chiều cao|cân nặng|số đo|thông số)[^,?]*,\s*",
    flags=re.IGNORECASE,
)
_SKU_TOKEN_RE = re.compile(r"\b[A-Za-z]{1,5}[-_]?\d{2,7}\b")
_MARKDOWN_STRIP_RE = re.compile(r"[*_`]+")
_NON_ALNUM_SPACE_RE = re.compile(r"[^\w\s]+", re.UNICODE)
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
_DISALLOWED_QUICK_REPLY_RE = re.compile(r"\bso\s*sánh\b", re.IGNORECASE)
_ACCESSORY_ADVICE_ITEM_RE = re.compile(
    r"(?:trang\s*sức|khuyên\s*tai|dây\s*chuyền|vòng\s*tay|giày|sandal|túi\s*xách|clutch|\bnón\b|\bmũ\b|mắt\s*kính|kính\s*mát)",
    re.IGNORECASE,
)
_SIMILAR_IMAGE_REQUEST_RE = re.compile(
    r"(?:giống|tương\s*tự|có\s*bán\s*(?:mẫu|cái|bộ|váy|áo|quần)\s*(?:này|như\s*này)|shop\s*có\s*(?:mẫu|cái|váy|áo|quần)\s*(?:này|như\s*này))",
    re.IGNORECASE,
)
_PAIRING_EXISTING_RE = re.compile(
    r"(?:phối|\bmix\b|kết\s*hợp|mặc\s*(?:cùng|với)|hợp\s*(?:với|cùng)|đi\s*kèm|mặc\s+(?:áo|quần|váy|chân\s*váy)\s*(?:nào|gì))",
    re.IGNORECASE,
)


def _upcoming_season_hint(today: date | None = None) -> str:
    """Return a concise Vietnamese description of upcoming seasonal occasions based on current date."""
    month = (today or date.today()).month
    if month in (11, 12):
        return "mùa lễ hội cuối năm sắp tới như Giáng Sinh (Noel), tiệc cuối năm và Tết Nguyên Đán"
    if month in (1, 2):
        return "dịp Tết Nguyên Đán, du xuân đầu năm và thời tiết mát mẻ đầu xuân"
    if month in (3, 4):
        return "mùa xuân hè, kỳ nghỉ lễ 30/4–1/5 và các chuyến đi chơi/du lịch sắp tới"
    if month in (5, 6, 7, 8):
        return "mùa hè năng động, dạo phố, đi chơi và du lịch biển"
    return "mùa thu dịu mát, đi làm công sở, dạo phố và dịp 20/10 sắp tới"


def _is_pairing_with_existing_garment(context: PipelineContext) -> bool:
    """Return True when the customer wants to buy an item from the shop to pair with their own garment."""
    msg = (context.original_message or "").strip()
    if not msg or _SIMILAR_IMAGE_REQUEST_RE.search(msg):
        return False
    if context.images and (context.active_category or _PAIRING_EXISTING_RE.search(msg)):
        return True
    if not context.images and context.active_category and _PAIRING_EXISTING_RE.search(msg):
        return len(extract_all_categories(msg)) >= 2
    return False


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


def _is_asking_measurements(focus: str) -> bool:
    """Return True when the focus question is asking the customer for height, weight, or body measurements."""
    if not focus:
        return False
    focus_cf = focus.casefold()
    has_measurement_term = any(
        kw in focus_cf
        for kw in ("chiều cao", "cân nặng", "số đo", "vòng eo", "vòng ngực", "vòng hông", "chọn size", "tư vấn size")
    )
    if not has_measurement_term:
        return False
    return any(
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


def _ensure_single_product_accessory_quick_reply(
    chips: list[str],
    product_count: int,
    ai_reply: str = "",
    is_accessory_request: bool = False,
    has_active_product: bool | None = None,
) -> list[str]:
    """Ensure 'Gợi ý phụ kiện đi kèm' is present when advising 1 product, and 'Lên đơn mẫu này' on accessory turns."""
    focus = _extract_focus_question(ai_reply)
    if is_accessory_request:
        filtered = [chip for chip in chips if isinstance(chip, str) and not _ACCESSORY_CHIP_RE.search(chip)]
        effective_has_active = (product_count >= 1) if has_active_product is None else has_active_product
        if not effective_has_active:
            return [
                chip
                for chip in filtered
                if not _ORDER_CHIP_RE.search(chip) and "size mẫu này" not in chip.casefold()
            ]
        if not filtered or not _is_accessory_advice_reply(ai_reply):
            return filtered
        if any(_ORDER_CHIP_RE.search(chip) for chip in filtered):
            return filtered
        return _insert_chip_before_other(filtered, ORDER_QUICK_REPLY)
    if product_count != 1 or not chips or _is_accessory_advice_reply(ai_reply) or _is_asking_measurements(focus):
        return chips
    if any(isinstance(chip, str) and _ACCESSORY_CHIP_RE.search(chip) for chip in chips):
        return chips
    return _insert_chip_before_other(chips, ACCESSORY_QUICK_REPLY)


def _build_accessory_context(context: PipelineContext, active_items: list[dict]) -> dict:
    """Build structured outfit description and usage context payload for accessory styling."""
    return {
        "has_active_product": bool(context.active_product_names or active_items),
        "active_products": [
            {
                "product_name": item.get("product_name"),
                "category": item.get("category"),
                "colors": item.get("colors"),
                "length": item.get("length"),
                "fit": item.get("fit"),
                "styles": item.get("styles"),
                "description": item.get("description"),
            }
            for item in active_items
        ],
        "customer_outfit_description": context.accessory_outfit_description,
        "usage_context": context.accessory_usage_context,
        "has_image": bool(context.images),
    }


def _filter_multi_product_quick_replies(chips: list[str], product_count: int) -> list[str]:
    """Strip disallowed chips (e.g. compare) and single-product actions when advising 2+ products."""
    filtered = [
        chip
        for chip in chips
        if isinstance(chip, str) and not _DISALLOWED_QUICK_REPLY_RE.search(chip)
    ]
    if product_count < 2:
        return filtered
    return [
        chip
        for chip in filtered
        if not _SINGLE_PRODUCT_ONLY_QUICK_REPLY_RE.search(chip)
    ]


def _normalize_match_text(text: str) -> str:
    normalized = unicodedata.normalize("NFC", text or "").replace("\u00a0", " ")
    normalized = _MARKDOWN_STRIP_RE.sub("", normalized)
    return " ".join(normalized.split()).casefold()


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text or "")
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return stripped.replace("đ", "d").replace("Đ", "D")


def _extract_sku_tokens(text: str) -> set[str]:
    return {
        m.replace("-", "").replace("_", "").casefold()
        for m in _SKU_TOKEN_RE.findall(text or "")
    }


def _item_mentioned_in_reply(item, normalized_reply: str, reply_skus: set[str]) -> bool:
    if item.product_name:
        norm_name = _normalize_match_text(item.product_name)
        if norm_name and norm_name in normalized_reply:
            return True
        plain_name = " ".join(_NON_ALNUM_SPACE_RE.sub(" ", _strip_accents(norm_name)).split())
        plain_reply = " ".join(_NON_ALNUM_SPACE_RE.sub(" ", _strip_accents(normalized_reply)).split())
        if plain_name and plain_name in plain_reply:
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
    "style_refresh": ["Năng động trẻ trung", "Thanh lịch tối giản", "Nữ tính dịu dàng", "Cá tính"],
    "fit_length": ["Váy / Áo dáng ngắn", "Dáng midi / dài", "Phom ôm tôn dáng", "Phom suông / xòe"],
    "color": ["Tông sáng / Pastel", "Tông tối / Trung tính", "Họa tiết nổi bật"],
    "material": ["Chất thoáng mát (voan, cotton)", "Chất đứng phom (tweed, kaki)"],
    "budget": ["Dưới 500k", "500k - 1 triệu", "Trên 1 triệu"],
    "body_profile": ["Gợi ý luôn không cần số đo"],
}

_CATEGORY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?<!\w)(?:set\s*đồ|bộ\s*đồ|set)(?!\w)", re.IGNORECASE), "Set đồ"),
    (re.compile(r"(?<!\w)chân\s*váy(?!\w)", re.IGNORECASE), "Chân váy"),
    (re.compile(r"(?<!\w)(?:váy\s*đầm|váy\s*liền|đầm)(?!\w)", re.IGNORECASE), "Váy / Đầm"),
    (re.compile(r"(?<!chân\s)(?<!\w)váy(?!\w)", re.IGNORECASE), "Váy / Đầm"),
    (re.compile(r"(?<!\w)(?:áo\s*khoác|blazer)(?!\w)", re.IGNORECASE), "Áo khoác"),
    (re.compile(r"(?<!\w)áo\s*sơ\s*mi(?!\w)", re.IGNORECASE), "Áo sơ mi"),
    (re.compile(r"(?<!\w)áo\s*thun(?!\w)", re.IGNORECASE), "Áo thun"),
    (re.compile(r"(?<!\w)quần(?!\s+áo\b)(?!\w)", re.IGNORECASE), "Quần"),
    (re.compile(r"(?<!quần\s)(?<!\w)áo(?!\s*(?:khoác|sơ\s*mi|thun)\b)(?!\w)", re.IGNORECASE), "Áo"),
    (re.compile(r"(?<!\w)jumpsuit(?!\w)", re.IGNORECASE), "Jumpsuit"),
]

_OCCASION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"đi làm|công sở|văn phòng", re.IGNORECASE), "Đi làm / Công sở"),
    (re.compile(r"đi chơi|cafe|dạo phố|hẹn hò", re.IGNORECASE), "Đi chơi / Cafe"),
    (re.compile(r"dự tiệc|đi tiệc|tiệc cưới|đám cưới|sự kiện|tốt nghiệp|kỷ yếu|bế giảng|khai giảng|lễ hội|họp lớp|tân gia|khai trương|sinh nhật", re.IGNORECASE), "Dự tiệc"),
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
        if not cleaned or len(cleaned) > 48 or _DISALLOWED_QUICK_REPLY_RE.search(cleaned):
            continue
        key = cleaned.casefold()
        if key not in seen:
            seen.add(key)
            result.append(cleaned)
        if len(result) >= 4:
            break
    return result


def _extract_handoff_flag(raw_reply: str) -> tuple[str, bool]:
    """Detect and strip <<HANDOFF_TO_STAFF>> tag from an LLM reply."""
    text = (raw_reply or "").strip()
    if not text:
        return "", False
    if _HANDOFF_TAG_RE.search(text):
        cleaned = _HANDOFF_TAG_RE.sub("", text).strip()
        return cleaned, True
    return text, False


def _format_support_handoff_reply() -> str:
    return (
        "Với thắc mắc này để đảm bảo thông tin chính xác nhất, "
        "Selene xin phép chuyển cuộc trò chuyện sang cho **nhân viên hỗ trợ Selene** "
        "để kiểm tra và hỗ trợ trực tiếp cho bạn ngay nhé! ✨"
    )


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


_PICK_RECOMMENDED_ITEM_RE = re.compile(
    r"(?:thích|ưng|chọn|ấn\s*tượng|quan\s*tâm)\s*(?:với\s*)?(?:mẫu|bộ|chiếc|cái|set|áo|váy|đầm|quần|chân\s*váy)[^?]{0,40}\bnào\b",
    re.IGNORECASE,
)
_PAIRING_RELATION_RE = re.compile(
    r"(?:phối\s*(?:cùng|với)|mặc\s*(?:cùng|với)|kết\s*hợp\s*(?:cùng|với)|đi\s*kèm)",
    re.IGNORECASE,
)


def _is_asking_to_choose_category(focus: str, focus_cf: str, has_retrieved_items: bool) -> tuple[bool, list[str]]:
    """Return (True, options) ONLY when the question genuinely asks the customer to pick a garment category."""
    if _PICK_RECOMMENDED_ITEM_RE.search(focus):
        return False, []
    explicit_cat_phrase = any(
        kw in focus_cf
        for kw in (
            "loại quần áo",
            "loại trang phục",
            "loại đồ",
            "món đồ nào",
            "kiểu đồ nào",
            "thích mặc gì",
            "tìm món gì",
            "mua gì",
            "đồ gì",
        )
    )
    cat_opts = _match_ordered_options(focus, _CATEGORY_PATTERNS)
    if explicit_cat_phrase:
        return True, (cat_opts if len(cat_opts) >= 2 else _QUICK_REPLY_OPTIONS["category"])
    # Avoid mistaking pairing questions ("mẫu áo nào phối cùng chân váy này") for a category-choice prompt
    if has_retrieved_items or _PAIRING_RELATION_RE.search(focus):
        return False, []
    if len(cat_opts) >= 2:
        return True, cat_opts[:4]
    return False, []


def _detect_focus_dimensions(focus: str, has_products: bool) -> list[tuple[str, list[str]]]:
    """Detect which shopping criteria (category, occasion, style, etc.) the focus question is asking about."""
    focus_cf = focus.casefold()
    dimension_matches: list[tuple[str, list[str]]] = []

    asks_category, cat_opts = _is_asking_to_choose_category(focus, focus_cf, has_products)
    if asks_category:
        dimension_matches.append(("category", cat_opts[:4]))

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

    return dimension_matches


def _chip_matches_dimension(chip: str, dim: str) -> bool:
    """Return True if a quick-reply chip text belongs to the given criterion dimension."""
    chip_cf = (chip or "").casefold()
    if dim == "category":
        return bool(_match_ordered_options(chip, _CATEGORY_PATTERNS))
    if dim == "occasion":
        return bool(_match_ordered_options(chip, _OCCASION_PATTERNS))
    if dim == "style":
        return bool(_match_ordered_options(chip, _STYLE_PATTERNS))
    if dim == "fit_length":
        return bool(
            _match_ordered_options(chip, _LENGTH_PATTERNS)
            or _match_ordered_options(chip, _FIT_PATTERNS)
            or "cả hai" in chip_cf
        )
    if dim == "color":
        return bool(
            _match_ordered_options(chip, _COLOR_PATTERNS)
            or any(kw in chip_cf for kw in ("màu", "tông", "pastel", "họa tiết", "trắng", "đen", "be", "kem", "hồng", "xanh", "đỏ", "nâu", "vàng", "tím"))
        )
    if dim == "material":
        return any(kw in chip_cf for kw in ("chất", "thoáng mát", "đứng phom", "voan", "cotton", "tweed", "kaki", "lụa", "linen", "ren", "thun"))
    if dim == "budget":
        return any(kw in chip_cf for kw in ("dưới", "trên", "triệu", "00k", "tầm giá", "ngân sách", "giá"))
    return False


def _combine_dimension_options(dimension_matches: list[tuple[str, list[str]]], has_products: bool) -> list[str]:
    if len(dimension_matches) == 1:
        return dimension_matches[0][1][:4]
    if dimension_matches[0][0] == "category" and not has_products:
        return dimension_matches[0][1][:4]
    combined: list[str] = []
    for _, opts in dimension_matches[:2]:
        for opt in opts[:2]:
            if opt not in combined:
                combined.append(opt)
    return combined[:4]


_ALL_DIMENSIONS = ("category", "occasion", "style", "fit_length", "color", "material", "budget")
_FOCUS_STOPWORDS = {
    "và", "hay", "hoặc", "như", "thế", "nào", "của", "cho", "bạn", "mình", "shop",
    "selene", "mẫu", "này", "đó", "kia", "khác", "nhé", "ạ", "vậy", "thì", "là",
    "có", "không", "được", "để", "với", "cùng", "đi", "mặc", "xem", "tìm", "mua",
    "chọn", "lọc", "gợi", "ý", "thêm", "hơn", "nhất", "rất", "quá", "lắm",
}


def _chip_overlaps_focus(chip: str, focus_cf: str) -> bool:
    """Return True if the chip's meaningful terms appear directly in the AI's focus question."""
    words = [
        w
        for w in re.findall(r"[\w]+", (chip or "").casefold())
        if len(w) >= 2 and w not in _FOCUS_STOPWORDS
    ]
    if not words:
        return False
    hits = sum(1 for w in words if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", focus_cf))
    return hits >= 2 or (len(words) == 1 and hits == 1 and len(words[0]) >= 4)


def _chip_belongs_to_unasked_dimension(chip: str, asked_dims: list[str]) -> bool:
    """Return True if the chip clearly belongs to a criterion dimension that was NOT asked."""
    return any(
        dim not in asked_dims and _chip_matches_dimension(chip, dim)
        for dim in _ALL_DIMENSIONS
    )


def _align_quick_replies_with_reply(
    ai_reply: str,
    chips: list[str],
    conversation_intent: str = "new_search",
    retrieved_items: list | None = None,
    clarify_topic: str = "",
) -> list[str]:
    """Ensure LLM quick replies match the exact question asked at the end of ai_reply."""
    if conversation_intent in ("compare", "chitchat"):
        return []
    if conversation_intent == "clarify":
        if clarify_topic in ("measurement", "size_guide", "policy", "general_advice"):
            return []
        if clarify_topic == "body_profile":
            return ["Gợi ý luôn không cần số đo"]

    focus = _extract_focus_question(ai_reply)
    if not focus:
        return []
    focus_cf = focus.casefold()
    has_products = bool(retrieved_items)

    # Asking for measurements: let the customer type height/weight instead of showing unrelated buttons
    if _is_asking_measurements(focus):
        return []

    if not chips:
        dimension_matches = _detect_focus_dimensions(focus, has_products)
        if dimension_matches:
            return _combine_dimension_options(dimension_matches, has_products)
        return []

    # Pairing yes/no offer
    if (
        any(kw in focus_cf for kw in ("phối cùng", "áo phối", "kết hợp", "mix đồ", "phối đồ", "mặc cùng"))
        and not _PICK_RECOMMENDED_ITEM_RE.search(focus)
        and any(kw in focus_cf for kw in ("có muốn", "muốn mình", "gợi ý thêm", "không ạ", "chưa ạ"))
    ):
        has_yes_no = any(
            any(kw in c.casefold() for kw in ("có", "không", "gợi ý", "xem mẫu khác"))
            for c in chips
        )
        if not has_yes_no:
            return ["Có, gợi ý giúp mình", "Không cần đâu", "Xem mẫu khác nhé"]

    dimension_matches = _detect_focus_dimensions(focus, has_products)
    if dimension_matches:
        asked_dims = [dim for dim, _ in dimension_matches]
        matching_chips = [
            chip
            for chip in chips
            if any(_chip_matches_dimension(chip, dim) for dim in asked_dims)
            or (_chip_overlaps_focus(chip, focus_cf) and not _chip_belongs_to_unasked_dimension(chip, asked_dims))
        ]
        if len(matching_chips) >= 2:
            return matching_chips[:4]
        fallback_opts = _combine_dimension_options(dimension_matches, has_products)
        if matching_chips:
            merged = list(matching_chips)
            seen_cf = {c.casefold() for c in merged}
            for opt in fallback_opts:
                opt_cf = opt.casefold()
                if opt_cf not in seen_cf and not any(opt_cf in m or m in opt_cf for m in seen_cf):
                    merged.append(opt)
                    seen_cf.add(opt_cf)
                if len(merged) >= 4:
                    break
            return merged
        return fallback_opts

    # When asking "bạn thích mẫu áo nào..." after showing products, strip nonsensical bare category chips (e.g. ["Áo", "Chân váy"])
    if has_products and _PICK_RECOMMENDED_ITEM_RE.search(focus):
        bare_category_labels = {
            "áo", "quần", "chân váy", "váy / đầm", "váy", "đầm", "set đồ", "set bộ", "áo khoác",
        }
        cleaned = [c for c in chips if c.strip().casefold() not in bare_category_labels]
        if cleaned:
            return cleaned
        return ["Lọc theo tầm giá", "Xem mẫu khác nhé"] if len(retrieved_items or []) >= 2 else ["Tư vấn chọn size mẫu này", "Xem mẫu khác nhé"]

    if not has_products and "?" not in ai_reply and not any(
        kw in focus_cf for kw in ("bạn có muốn", "muốn mình", "gợi ý thêm", "xem thêm", "không ạ", "chưa ạ")
    ):
        return []

    return chips


def _build_contextual_quick_replies(
    ai_reply: str,
    retrieved_items: list,
    conversation_intent: str = "new_search",
    is_accessory_request: bool = False,
    has_active_product: bool | None = None,
    clarify_topic: str = "",
) -> list[str]:
    if conversation_intent in ("compare", "chitchat"):
        return []
    if conversation_intent == "clarify":
        if clarify_topic in _QUICK_REPLY_OPTIONS:
            return list(_QUICK_REPLY_OPTIONS[clarify_topic])
        return []

    focus = _extract_focus_question(ai_reply)
    if is_accessory_request:
        focus_cf = focus.casefold()
        if any(kw in focus_cf for kw in ("dịp nào", "bối cảnh", "hoàn cảnh", "mặc đi đâu")):
            return list(_QUICK_REPLY_OPTIONS["occasion"])
        if has_active_product is False or not _is_accessory_advice_reply(ai_reply):
            return []
        return ["Tư vấn chọn size mẫu này", ORDER_QUICK_REPLY, "Xem mẫu khác nhé"]

    if not focus:
        return []
    focus_cf = focus.casefold()

    # 1. Đề xuất phối đồ / kết hợp trang phục (chỉ khi là câu đề nghị Có/Không, không phải câu hỏi "mẫu nào")
    if (
        any(kw in focus_cf for kw in ("phối cùng", "áo phối", "kết hợp", "mix đồ", "phối đồ", "mặc cùng"))
        and not _PICK_RECOMMENDED_ITEM_RE.search(focus)
        and any(kw in focus_cf for kw in ("có muốn", "muốn mình", "gợi ý thêm", "không ạ", "chưa ạ"))
    ):
        return ["Có, gợi ý giúp mình", "Không cần đâu", "Xem mẫu khác nhé"]

    # 2. Phân tích đúng tiêu chí mà câu hỏi cuối cùng đang hỏi (tránh lan man sang tiêu chí khác)
    dimension_matches = _detect_focus_dimensions(focus, bool(retrieved_items))
    if dimension_matches:
        return _combine_dimension_options(dimension_matches, bool(retrieved_items))

    # 3. Hỏi số đo / chiều cao / cân nặng để chọn size: để khách tự nhập số đo, không gợi ý nút lan man
    product_count = len(retrieved_items or [])
    if _is_asking_measurements(focus):
        return []

    # 4. Đang gợi ý danh sách sản phẩm (2+ sản phẩm: không gợi ý tư vấn size, chốt đơn, phụ kiện, so sánh)
    if product_count >= 2:
        return ["Lọc theo tầm giá", "Xem mẫu khác nhé"]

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
    if context.conversation_intent == "clarify":
        cat_phrase = f" các mẫu {context.active_category_label.lower()}" if context.active_category_label else " sản phẩm"
        topic = context.clarify_topic
        if topic == "body_profile":
            target_phrase = (
                f"các mẫu **{context.active_category_label.lower()}**"
                if context.active_category_label
                else "trang phục"
            )
            usage_ctx = _extract_user_usage_context(context.original_message, context.history)
            usage_phrase = f" cho dịp **{usage_ctx}**" if usage_ctx else ""
            return (
                f"Dạ vâng ạ! Để Selene tư vấn {target_phrase}{usage_phrase} thật chuẩn vóc dáng và tôn lên ưu điểm của bạn, "
                "bạn chia sẻ giúp mình một vài thông tin cá nhân trước nhé:\n"
                "- **Chiều cao & cân nặng** (hoặc số đo 3 vòng nếu tiện)\n"
                "- **Dáng người** (vd: đồng hồ cát, quả lê, quả táo, hình chữ nhật, tam giác ngược)\n"
                "- **Tông da** & **điểm muốn che / tiêu chuẩn riêng** (nếu có)\n\n"
                "Bạn chỉ cần nhắn ngắn gọn các thông tin tiện chia sẻ, Selene sẽ gợi ý ngay các mẫu phù hợp nhất cho bạn nhé! ✨"
            )
        if topic == "occasion":
            if context.active_category_label:
                return (
                    f"Dạ vâng ạ! Với {context.active_category_label.lower()}, bạn dự định mặc trong hoàn cảnh nào "
                    "(như đi làm, đi chơi, dự tiệc hay mặc hằng ngày) để Selene chọn mẫu phù hợp nhất cho bạn nhé?"
                )
            return (
                "Bạn dự định mặc trang phục này trong hoàn cảnh nào "
                "(như đi làm, đi chơi, dự tiệc hay mặc hằng ngày) để Selene tư vấn mẫu phù hợp nhất cho bạn nhé?"
            )
        if topic == "budget":
            return f"Bạn muốn lọc{cat_phrase} trong tầm giá khoảng bao nhiêu để Selene chọn chuẩn nhất ạ?"
        if topic == "measurement":
            return "Dạ vâng ạ! Bạn nhắn giúp Selene **chiều cao, cân nặng** (hoặc số đo vòng eo/ngực/hông nếu tiện) để mình đối chiếu bảng size chọn size chuẩn nhất cho bạn nhé!"
        if topic == "color":
            return f"Bạn thích{cat_phrase} theo tông màu nào để Selene lọc giúp bạn ạ?"
        if topic == "material":
            return f"Bạn ưu tiên chất liệu nào cho{cat_phrase} để Selene lọc giúp bạn ạ?"
        if topic == "style":
            return f"Bạn muốn lọc{cat_phrase} theo phong cách nào ạ?"
        if topic == "style_refresh":
            prefs = context.user_preferences
            current_styles = list(prefs.preferred_styles or []) if prefs else []
            if current_styles:
                style_labels = {
                    "cong_so": "công sở / thanh lịch",
                    "nang_dong": "năng động",
                    "nu_tinh": "nữ tính",
                    "du_tiec": "dự tiệc sang trọng",
                    "di_bien": "đi biển / phóng khoáng",
                    "thanh_lich": "thanh lịch",
                    "toi_gian": "tối giản",
                    "ca_tinh": "cá tính",
                }
                mapped = [style_labels.get(s, s.replace("_", " ")) for s in current_styles[:2]]
                style_hint = ", ".join(mapped)
                return (
                    f"Selene rất hào hứng cùng bạn làm mới tủ đồ! Bình thường bạn hay thiên về nét {style_hint} — "
                    "lần này bạn muốn thử chuyển sang phong cách mới nào (vd: năng động trẻ trung, thanh lịch tối giản, nữ tính dịu dàng hay cá tính nổi bật) để Selene chọn riêng cho bạn nhé?"
                )
            return (
                "Rất tuyệt khi bạn muốn làm mới phong cách! Để Selene gợi ý đúng gu và tôn dáng bạn nhất, "
                "bạn đang muốn thử hướng phong cách mới nào (như năng động trẻ trung, thanh lịch tối giản, nữ tính dịu dàng hay cá tính) ạ?"
            )
        if topic == "fit_length":
            return f"Bạn thích phom dáng hay độ dài như thế nào cho{cat_phrase} ạ?"
        if topic == "size_guide":
            return (
                "Dưới đây là bảng size tham khảo của Selene ạ:\n"
                "- **Size 2**: Ngực 80–84 cm | Eo 64–68 cm | Hông 86–90 cm (40–49 kg)\n"
                "- **Size 4**: Ngực 84–88 cm | Eo 68–72 cm | Hông 90–94 cm (50–59 kg)\n"
                "- **Size 6**: Ngực 88–92 cm | Eo 72–76 cm | Hông 94–98 cm (60–69 kg)\n"
                "- **Size 8**: Ngực 92–96 cm | Eo 76–80 cm | Hông 98–102 cm (70–79 kg)\n"
                "- **Size 10**: Ngực 96–100 cm | Eo 80–84 cm | Hông 102–106 cm (80–90 kg)\n"
                "Nếu bạn muốn chọn size chính xác, cứ nhắn chiều cao và cân nặng để Selene tư vấn nhé!"
            )
        if topic == "policy":
            msg_cf = (context.original_message or "").casefold()
            sections: list[str] = []
            if any(
                kw in msg_cf
                for kw in ("đổi", "trả hàng", "hoàn tiền", "hàng lỗi", "không vừa", "tem mác")
            ):
                sections.append(
                    "**Chính sách đổi trả & hoàn tiền tại Selene:**\n"
                    "- **Đổi / trả hàng**: Hỗ trợ đổi, trả miễn phí tại nhà nếu không hài lòng hoặc mặc không vừa "
                    "(điều kiện: giữ sản phẩm và tem mác đầy đủ, liên hệ bộ phận hỗ trợ để được hướng dẫn).\n"
                    "- **Hàng lỗi**: Cam kết hoàn tiền 100% khi hàng bị lỗi.\n"
                    "- **Hoàn tiền đơn đã thanh toán bị hủy**: Khi đơn đã thanh toán bị hủy bởi admin/nhân viên, "
                    "hệ thống sẽ gửi email hướng dẫn bạn liên hệ bộ phận hỗ trợ / hotline để được hoàn tiền."
                )
            if any(
                kw in msg_cf
                for kw in ("thanh toán", "chuyển khoản", "cod", "sepay", "vietqr", "qr", "trả tiền")
            ):
                sections.append(
                    "**Chính sách thanh toán tại Selene** (hỗ trợ 3 phương thức):\n"
                    "- **COD (Thanh toán khi nhận hàng)**: Đơn tạo ở trạng thái chờ xác nhận và gửi email xác nhận ngay.\n"
                    "- **Chuyển khoản ngân hàng**: Đơn ở trạng thái chưa thanh toán, bạn chuyển khoản kèm mã tham chiếu đơn hàng để cửa hàng kiểm tra.\n"
                    "- **Thanh toán QR qua SePay**: Quét mã VietQR với nội dung chuyển khoản bắt buộc là mã đơn hàng; "
                    "hệ thống tự động xác nhận đã thanh toán khi nhận đủ số tiền và gửi email xác nhận."
                )
            if any(kw in msg_cf for kw in ("hủy đơn", "tự hủy", "huỷ đơn", "tự huỷ")):
                sections.append(
                    "**Chính sách hủy đơn hàng tại Selene:**\n"
                    "- Khách hàng chỉ được tự hủy đối với đơn thanh toán **COD** và chỉ khi đơn đang ở trạng thái **Chờ xác nhận**.\n"
                    "- Đơn thanh toán qua **Chuyển khoản ngân hàng** hoặc **SePay (QR)** không được phép tự hủy "
                    "(vui lòng liên hệ bộ phận hỗ trợ / hotline nếu cần xử lý).\n"
                    "- Khi hủy đơn thành công, hệ thống tự động hoàn lại tồn kho và gửi email thông báo hủy đơn."
                )
            if sections:
                if _UNCOVERED_POLICY_OR_STAFF_RE.search(msg_cf):
                    context.handoff_to_staff = True
                    context.handoff_reason = "unclear_or_policy_support"
                    sections.append(
                        "Với các thông tin còn lại chưa rõ, Selene xin phép chuyển cuộc trò chuyện sang cho "
                        "**nhân viên hỗ trợ Selene** để kiểm tra và tư vấn chính xác nhất cho bạn nhé! ✨"
                    )
                return "\n\n".join(sections)
            context.handoff_to_staff = True
            context.handoff_reason = "unclear_or_policy_support"
            return _format_support_handoff_reply()
        return "Bạn cho Selene biết thêm tiêu chí hoặc câu hỏi cụ thể để mình hỗ trợ chuẩn xác nhất nhé!"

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
                else ""
            )
        )
        outfit_desc = (context.accessory_outfit_description or "").strip()
        usage_ctx = (context.accessory_usage_context or "").strip()
        if not target_name and not outfit_desc and not context.images:
            return (
                "Để Selene gợi ý phụ kiện đi kèm chuẩn gu nhất, bạn chia sẻ giúp mình "
                "**mô tả trang phục** (kiểu dáng, màu sắc, chất liệu) và **bối cảnh sử dụng** "
                "(đi làm, đi chơi, dự tiệc hay du lịch) nhé!"
            )

        outfit_label = (
            f"**{target_name}**"
            if target_name
            else (f"bộ trang phục **{outfit_desc}**" if outfit_desc else "trang phục bạn vừa chia sẻ")
        )
        context_phrase = f" trong bối cảnh **{usage_ctx}**" if usage_ctx else ""
        usage_cf = usage_ctx.casefold()

        if any(kw in usage_cf for kw in ("tiệc", "cưới", "gala", "sự kiện", "buổi tối")):
            return (
                f"Để tổng thể với {outfit_label}{context_phrase} sang trọng và nổi bật hơn, Selene gợi ý bạn phối cùng các phụ kiện sau nhé:\n"
                "- **Trang sức**: Khuyên tai dáng mảnh đính đá/ngọc trai và dây chuyền tinh tế tông vàng nhạt hoặc bạc để bắt sáng dưới ánh đèn.\n"
                "- **Giày / Dép**: Giày cao gót mũi nhọn hoặc sandal quai mảnh tông ánh kim, nude hoặc đen giúp tôn dáng.\n"
                "- **Túi xách**: Clutch cầm tay hoặc túi mini dây xích phom nhỏ gọn đồng điệu màu trang sức.\n"
                "- **Nón / Mũ**: Không gian tiệc tối trang trọng nên lược bỏ nón để giữ vẻ thanh lịch cho kiểu tóc.\n"
                "- **Mắt kính**: Có thể bỏ qua khi dự tiệc buổi tối hoặc trong nhà để tổng thể tinh tế hơn."
            )
        if any(kw in usage_cf for kw in ("công sở", "đi làm", "phỏng vấn", "văn phòng")):
            return (
                f"Để tổng thể với {outfit_label}{context_phrase} chỉn chu và thanh lịch hơn, Selene gợi ý bạn phối cùng các phụ kiện sau nhé:\n"
                "- **Trang sức**: Khuyên tai nụ nhỏ/ngọc trai tối giản và đồng hồ dây mảnh hoặc vòng tay tinh tế.\n"
                "- **Giày / Dép**: Giày slingback, loafer hoặc cao gót đế vừa (3–5cm) tông đen, kem hoặc nâu da bò.\n"
                "- **Túi xách**: Túi tote hoặc túi đeo vai phom cứng vừa vặn, tông trung tính gọn gàng cho môi trường làm việc.\n"
                "- **Nón / Mũ**: Nên lược bỏ khi ở văn phòng để giữ sự chuyên nghiệp.\n"
                "- **Mắt kính**: Kính gọng mảnh thanh lịch khi di chuyển ngoài trời."
            )
        if any(kw in usage_cf for kw in ("du lịch", "đi biển", "ngoài trời", "trời nắng", "mùa hè")):
            return (
                f"Để tổng thể với {outfit_label}{context_phrase} nhẹ nhàng và ăn ảnh hơn, Selene gợi ý bạn phối cùng các phụ kiện sau nhé:\n"
                "- **Trang sức**: Khuyên tai dáng mảnh hoặc vòng cổ layer nhẹ nhàng tông vàng ấm/ngọc trai.\n"
                "- **Giày / Dép**: Sandal quai mảnh đế bệt, dép cói hoặc sneaker trắng thoải mái di chuyển.\n"
                "- **Túi xách**: Túi cói, túi tote vải hoặc túi đeo chéo nhỏ gọn tiện mang đồ cá nhân.\n"
                "- **Nón / Mũ**: Nón cói vành vừa hoặc mũ bucket vừa che nắng vừa tạo điểm nhấn du lịch.\n"
                "- **Mắt kính**: Kính mát gọng oval hoặc mắt mèo tông nâu trà/đen giúp nổi bật ngoài trời nắng."
            )
        return (
            f"Để tổng thể với {outfit_label}{context_phrase} hài hòa và nổi bật hơn, Selene gợi ý bạn phối cùng các phụ kiện sau nhé:\n"
            "- **Trang sức**: Khuyên tai dáng mảnh hoặc ngọc trai nhỏ, kết hợp dây chuyền mảnh tông vàng nhạt/bạc để tạo điểm nhấn tinh tế ở phần cổ.\n"
            "- **Giày / Dép**: Sandal quai mảnh hoặc giày cao gót mũi nhọn tông nude/trắng/đen giúp tôn dáng và kéo dài đôi chân; nếu muốn trẻ trung năng động có thể chọn loafer hoặc sneaker trắng.\n"
            "- **Túi xách**: Túi kẹp nách hoặc túi mini phom cứng tông trung tính (kem, be, đen) để cân bằng tổng thể.\n"
            "- **Nón / Mũ**: Nón cói vành vừa khi đi chơi/du lịch ngoài trời, hoặc mũ beret thanh lịch khi dạo phố.\n"
            "- **Mắt kính**: Kính mát gọng mảnh hoặc dáng mắt mèo tông nâu trà/đen giúp set đồ thêm thời thượng."
        )

    if context.category_exhausted and context.active_category_label:
        substyle_suffix = {
            "quan_short": " quần ngắn / quần short",
            "quan_dai": " quần dài",
            "chan_vay": " chân váy",
        }.get(context.active_substyle, "")
        cat_lower = f"{context.active_category_label.lower()}{substyle_suffix}"
        if context.active_category == "set_bo" and context.active_substyle:
            return (
                f"Hiện tại Selene đã hết thêm mẫu {cat_lower} tương đương đang còn hàng rồi ạ. "
                f"Bạn có muốn xem chi tiết hơn mẫu ở trên, hay tham khảo thêm các mẫu set bộ kiểu khác "
                f"(như set bộ quần dài hoặc chân váy) không ạ?"
            )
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

    if context.is_vague_query and not context.active_category:
        usage_labels = _extract_usage_labels(context.original_message)
        if usage_labels:
            usage_text = ", ".join(usage_labels)
            return (
                f"Selene rất sẵn lòng tư vấn trang phục {usage_text} thật đẹp cho bạn! "
                "Bạn đang muốn mua loại quần áo nào (như váy/đầm, áo, quần hay set đồ) để mình dễ gợi ý mẫu phù hợp nhất nhé?"
            )
        return (
            "Selene rất sẵn lòng tư vấn trang phục phù hợp nhất cho bạn! "
            "Trước tiên, bạn đang muốn mua loại quần áo nào (như váy/đầm, áo, quần hay set đồ) để mình dễ gợi ý nhé?"
        )

    if not context.retrieved_items:
        return (
            "Selene chưa tìm thấy sản phẩm phù hợp trong dữ liệu Qdrant. "
            "Bạn cho mình biết thêm loại trang phục hoặc phong cách bạn đang tìm nhé!"
        )

    prefs = context.user_preferences
    if prefs and prefs.has_body_profile:
        traits = []
        if prefs.height is not None:
            h_int = int(prefs.height) if float(prefs.height).is_integer() else prefs.height
            traits.append(f"cao {h_int}cm")
        if prefs.weight is not None:
            w_int = int(prefs.weight) if float(prefs.weight).is_integer() else prefs.weight
            traits.append(f"nặng {w_int}kg")
        if prefs.body_shape:
            traits.append(f"dáng {prefs.body_shape.lower()}")
        if prefs.skin_tone:
            traits.append(f"tông da {prefs.skin_tone.lower()}")
        trait_str = f" ({', '.join(traits)})" if traits else ""
        size_str = f" — gợi ý tham khảo **{prefs.recommended_size}**" if prefs.recommended_size else ""
        lines = [f"Dựa trên thông tin vóc dáng của bạn{trait_str}{size_str}, Selene gợi ý các mẫu phù hợp nhất:"]
    else:
        lines = ["Selene tìm thấy một số sản phẩm phù hợp cho bạn:"]
    fallback_items = context.retrieved_items[:4]
    for idx, item in enumerate(fallback_items, start=1):
        name = item.product_name or item.text or f"Sản phẩm {item.id}"
        raw_desc = (item.description or "").strip()
        if raw_desc:
            first_sentence = re.split(r"(?<=[.!?])\s+", " ".join(raw_desc.split()))[0]
            summary = first_sentence[:90].rstrip(" ,;:-") + ("..." if len(first_sentence) > 90 else "")
        elif item.category_name:
            summary = f"Thiết kế thuộc dòng {item.category_name.lower()}, dễ mặc và tôn dáng."
        else:
            summary = "Thiết kế thanh lịch, dễ ứng dụng trong nhiều hoàn cảnh."
        if item.payload.get("stock_verified") and item.payload.get("in_stock") is False:
            summary = f"{summary} (Tạm hết hàng)"
        lines.append(f"{idx}. **{name}**: {summary}")
    if (
        context.conversation_intent in ("new_search", "alternative")
        and not context.images
        and not _extract_user_usage_context(context.original_message, context.history)
    ):
        lines.append(
            "\nBạn dự định mặc trang phục này trong dịp nào (đi làm, đi chơi, dự tiệc hay mặc hằng ngày) "
            "để Selene tư vấn thêm mẫu phù hợp nhất nhé?"
        )
    return "\n".join(lines)


def _advise_size_from_measurements(measurements: dict) -> str:
    """Return a concise Vietnamese size recommendation based on Selene's standard size chart."""
    height_cm = measurements.get("height_cm")
    weight_kg = measurements.get("weight_kg")
    if weight_kg is None:
        return ""
    if weight_kg < 40:
        size_label = "**Size 2** (phom nhỏ, bảng size tham khảo 40–49 kg)"
    elif weight_kg <= 49:
        size_label = "**Size 2** (40–49 kg)"
    elif weight_kg <= 59:
        size_label = "**Size 4** (50–59 kg)"
    elif weight_kg <= 69:
        size_label = "**Size 6** (60–69 kg)"
    elif weight_kg <= 79:
        size_label = "**Size 8** (70–79 kg)"
    elif weight_kg <= 90:
        size_label = "**Size 10** (80–90 kg)"
    else:
        size_label = "**Size 10** (mức lớn nhất trong bảng size chuẩn 80–90 kg — nhân viên sẽ hỗ trợ đối chiếu thêm số đo)"

    weight_str = f"{int(weight_kg) if float(weight_kg).is_integer() else weight_kg}kg"
    if height_cm:
        h_str = f"1m{height_cm - 100:02d}" if 100 <= height_cm < 200 else f"{height_cm}cm"
        return (
            f"Với chiều cao **{h_str}** và cân nặng **{weight_str}**, theo bảng size Selene bạn sẽ mặc đẹp nhất {size_label} "
            "(nếu sản phẩm có thiết kế Free size hoặc bạn thích mặc thoải mái hơn, nhân viên sẽ kiểm tra kỹ lại cho bạn khi lên đơn)."
        )
    return (
        f"Với cân nặng **{weight_str}**, theo bảng size Selene bạn sẽ phù hợp {size_label} "
        "(nếu tiện bạn có thể nhắn thêm chiều cao để mình kiểm tra kỹ hơn nhé)."
    )


def _format_order_confirm_reply(context: PipelineContext) -> tuple[str, list[str]]:
    """Build the pre-handoff order review & size consultation reply + confirmation quick replies."""
    product_names = [
        name.strip()
        for name in (context.active_product_names or [])
        if str(name).strip() and not _is_non_product_label(str(name))
    ]
    count = len(product_names)
    if count == 0:
        return (
            "Hiện danh sách sản phẩm dự kiến đặt đang trống rồi ạ. "
            "Bạn muốn xem thêm mẫu nào khác để Selene tư vấn lại cho bạn nhé?",
            ["Váy / Đầm", "Áo", "Quần", "Set đồ"],
        )

    oos_names: list[str] = []
    oos_norm_keys: set[str] = set()
    for item in context.retrieved_items or []:
        if item.payload.get("stock_verified") and item.payload.get("in_stock") is False:
            norm = _normalize_match_text(item.product_name or "")
            if norm:
                oos_norm_keys.add(norm)

    def _is_oos_name(name: str) -> bool:
        norm = _normalize_match_text(name)
        return bool(norm and any(norm in k or k in norm for k in oos_norm_keys))

    listed_lines = []
    for idx, name in enumerate(product_names, start=1):
        if _is_oos_name(name):
            oos_names.append(name)
            listed_lines.append(f"{idx}. **{name}** *(hiện tạm hết hàng)*")
        else:
            listed_lines.append(f"{idx}. **{name}**")
    listed = "\n".join(listed_lines)
    measurements = _extract_user_measurements(context.original_message, context.history)
    if measurements.get("height_cm") is None and context.user_preferences.height is not None:
        measurements["height_cm"] = int(round(context.user_preferences.height))
    if measurements.get("weight_kg") is None and context.user_preferences.weight is not None:
        measurements["weight_kg"] = context.user_preferences.weight
    size_advice = _advise_size_from_measurements(measurements)

    if context.clarify_topic == "order_remove":
        body = (
            f"Dạ bạn muốn bỏ sản phẩm số mấy (hoặc tên mẫu nào) trong **{count} sản phẩm** dưới đây ạ?\n"
            f"{listed}\n\n"
            "Bạn nhắn tên hoặc số thứ tự mẫu muốn bỏ để Selene cập nhật lại danh sách ngay nhé!"
        )
        return body, [f"Vâng, tôi muốn đặt {count} sản phẩm trên", "Thêm sản phẩm khác"]

    if context.clarify_topic == "order_add":
        body = (
            "Dạ bạn muốn thêm sản phẩm như thế nào ạ "
            "(ví dụ: loại trang phục như váy/đầm, áo, quần, set đồ; màu sắc, kiểu dáng, dịp mặc hoặc tên/mã mẫu)?\n\n"
            "Bạn nhắn nhu cầu giúp Selene để mình tìm đúng mẫu bạn cần nhé!"
        )
        return body, ["Váy / Đầm", "Áo", "Quần", "Set đồ"]

    oos_warning = ""
    if oos_names:
        oos_joined = ", ".join(f"**{n}**" for n in oos_names)
        oos_warning = (
            f"Lưu ý: Qua kiểm tra tồn kho hiện tại, {oos_joined} đang **tạm hết hàng**. "
            "Bạn có thể bỏ mẫu hết hàng hoặc chọn mẫu khác thay thế trước khi lên đơn nhé!\n\n"
        )

    size_section = (
        f"{size_advice}\n\n"
        if size_advice
        else (
            "Trước khi chốt đơn, bạn cho Selene xin **chiều cao và cân nặng** "
            "(hoặc số đo nếu tiện) để mình tư vấn size chuẩn nhất cho từng món nhé!\n\n"
        )
    )
    confirm_prompt = (
        f"Nếu bạn đã ưng **{count} sản phẩm** trên và muốn đặt ngay, "
        "bạn chỉ cần bấm xác nhận bên dưới để Selene chuyển sang nhân viên lên đơn cho bạn nhé! "
        "(Hoặc nếu muốn **bỏ bớt / thêm sản phẩm khác**, cứ nhắn để mình cập nhật lại ngay ạ ✨)"
    )
    reply = (
        f"Dạ vâng ạ! Selene đã rà soát lại lịch sử trò chuyện và tổng hợp **{count} sản phẩm** "
        f"của shop bạn đang quan tâm để chuẩn bị lên đơn:\n"
        f"{listed}\n\n"
        f"{oos_warning}"
        f"{size_section}"
        f"{confirm_prompt}"
    )
    chips = [f"Vâng, tôi muốn đặt {count} sản phẩm trên"]
    if count >= 2:
        chips.append("Bỏ bớt sản phẩm")
    chips.append("Thêm sản phẩm khác")
    return reply, chips


def _format_order_handoff_reply(context: PipelineContext) -> str:
    product_names = [
        name.strip()
        for name in (context.active_product_names or [])
        if str(name).strip() and not _is_non_product_label(str(name))
    ]
    measurements = _extract_user_measurements(context.original_message, context.history)
    if measurements.get("height_cm") is None and context.user_preferences.height is not None:
        measurements["height_cm"] = int(round(context.user_preferences.height))
    if measurements.get("weight_kg") is None and context.user_preferences.weight is not None:
        measurements["weight_kg"] = context.user_preferences.weight
    size_advice = _advise_size_from_measurements(measurements)
    size_note = f"\n{size_advice}\n" if size_advice else ""

    if len(product_names) == 1:
        return (
            "Dạ vâng ạ! Selene đã xác nhận đơn hàng gồm sản phẩm sau:\n"
            f"- **{product_names[0]}**\n"
            f"{size_note}\n"
            "Mình xin phép chuyển cuộc trò chuyện sang cho **nhân viên hỗ trợ Selene** để lên đơn ngay cho bạn nhé! ✨\n\n"
            "Trong lúc chờ nhân viên tiếp nhận, bạn có thể nhắn thêm **size/màu sắc** (nếu chưa chọn), "
            "**số điện thoại** và **địa chỉ nhận hàng** để được xử lý nhanh nhất ạ."
        )
    if len(product_names) > 1:
        listed = "\n".join(f"{idx}. **{name}**" for idx, name in enumerate(product_names, start=1))
        return (
            f"Dạ vâng ạ! Selene đã xác nhận đơn hàng gồm **{len(product_names)} sản phẩm**:\n"
            f"{listed}\n"
            f"{size_note}\n"
            "Mình xin phép chuyển cuộc trò chuyện sang cho **nhân viên hỗ trợ Selene** để lên đơn ngay cho bạn nhé! ✨\n\n"
            "Trong lúc chờ nhân viên tiếp nhận, bạn có thể nhắn thêm **size/màu sắc** (nếu chưa chọn), "
            "**số điện thoại** và **địa chỉ nhận hàng** để được xử lý nhanh nhất ạ."
        )
    return (
        "Dạ vâng ạ! Selene đã ghi nhận yêu cầu chốt đơn của bạn. "
        "Mình xin phép chuyển cuộc trò chuyện sang cho **nhân viên hỗ trợ Selene** để lên đơn ngay cho bạn nhé! ✨\n\n"
        "Trong lúc chờ nhân viên tiếp nhận, bạn có thể nhắn trước **tên/mã sản phẩm, size, màu sắc, "
        "số điện thoại** và **địa chỉ nhận hàng** để nhân viên hỗ trợ nhanh nhất ạ."
    )


class ResponseWorker(BaseWorker):
    """Generates the final user-facing answer using LLM, Qdrant context, and personalization mode."""

    def __init__(self, llm_client: LLMClient) -> None:
        self.llm_client = llm_client

    async def run(self, context: PipelineContext) -> PipelineContext:
        if context.conversation_intent == 'styling':
            from app.services.styling_response import respond_styling
            return await respond_styling(context, self.llm_client)
        if context.conversation_intent == "order_confirm":
            reply_text, confirm_chips = _format_order_confirm_reply(context)
            context.reply = reply_text
            if context.clarify_topic == "order_add" or not context.active_product_names:
                context.retrieved_items = []
            context.quick_replies = confirm_chips
            context.source = "order-confirm"
            return context
        if context.handoff_to_staff:
            if context.handoff_reason == "order_intent":
                context.reply = _format_order_handoff_reply(context)
            else:
                context.reply = _format_support_handoff_reply()
            context.retrieved_items = []
            context.quick_replies = []
            context.source = "handoff"
            return context

        prefs = context.user_preferences
        personalization_mode = (
            "personalized"
            if prefs.confidence_level in ("medium", "high")
            else "cold_start"
        )

        has_active_product = bool(context.active_product_names or context.retrieved_items)

        # Các bước hỏi tiêu chí lọc / xin số đo có câu hỏi và quick replies chuẩn xác:
        # trả lời trực tiếp không qua LLM để tránh LLM bị nhiễu bởi lịch sử sản phẩm trước đó.
        if context.conversation_intent == "clarify" and context.clarify_topic in (
            "budget",
            "color",
            "material",
            "style",
            "fit_length",
            "measurement",
        ):
            context.reply = _format_fallback_reply(context)
            context.source = "clarify-template"
            context.retrieved_items = []
            context.quick_replies = _build_contextual_quick_replies(
                context.reply,
                context.retrieved_items,
                context.conversation_intent,
                is_accessory_request=context.is_accessory_request,
                has_active_product=has_active_product,
                clarify_topic=context.clarify_topic,
            )
            return context

        if not self.llm_client.is_configured():
            context.reply = _format_fallback_reply(context)
            context.source = "handoff" if context.handoff_to_staff else "qdrant-fallback"
            if context.is_accessory_request or context.handoff_to_staff:
                context.retrieved_items = []
            if context.handoff_to_staff:
                context.quick_replies = []
                return context
            context.quick_replies = _ensure_single_product_accessory_quick_reply(
                _build_contextual_quick_replies(
                    context.reply,
                    context.retrieved_items,
                    context.conversation_intent,
                    is_accessory_request=context.is_accessory_request,
                    has_active_product=has_active_product,
                    clarify_topic=context.clarify_topic,
                ),
                len(context.retrieved_items),
                ai_reply=context.reply,
                is_accessory_request=context.is_accessory_request,
                has_active_product=has_active_product,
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

        desc_limit = 1000 if context.is_accessory_request else 800
        retrieved_payload = [
            {
                "product_id": item.product_id,
                "product_name": item.product_name,
                "category": item.category_name,
                "price": item.discount_price or item.original_price,
                "sizes": item.payload.get("sizes"),
                "colors": item.payload.get("colors"),
                "materials": item.payload.get("materials"),
                "length": item.payload.get("length"),
                "fit": item.payload.get("fit"),
                "styles": item.payload.get("styles"),
                "rerank_score": item.payload.get("rerank_score"),
                "stock_verified": bool(item.payload.get("stock_verified", False)),
                "in_stock": item.payload.get("in_stock"),
                "total_stock": item.payload.get("total_stock"),
                "available_variants": item.payload.get("available_variants"),
                "out_of_stock_sizes": item.payload.get("out_of_stock_sizes"),
                "is_active_in_conversation": _is_active_item(item),
                "personalization_reasons": item.payload.get("personalization_reasons") or [],
                "description": (
                    item.description
                    or item.text
                    or item.payload.get("document")
                    or ""
                )[:desc_limit],
            }
            for item in context.retrieved_items
        ]
        user_usage_context = _extract_user_usage_context(context.original_message, context.history)
        user_body_profile = (
            {
                "height_cm": prefs.height,
                "weight_kg": prefs.weight,
                "bust_cm": prefs.bust,
                "waist_cm": prefs.waist,
                "hip_cm": prefs.hip,
                "body_shape": prefs.body_shape or None,
                "skin_tone": prefs.skin_tone or None,
                "body_concerns": prefs.body_concerns,
                "usual_sizes": prefs.profile_usual_sizes or prefs.usual_sizes or None,
                "recommended_size": prefs.recommended_size or None,
                "body_styling_guidelines": prefs.body_styling_guidelines,
                "source": prefs.body_profile_source,
            }
            if prefs.has_body_profile
            else None
        )
        user_style_preferences = (
            {
                "preferred_styles": prefs.preferred_styles,
                "preferred_colors": prefs.preferred_colors,
                "preferred_categories": prefs.preferred_categories,
                "preferred_fits": prefs.preferred_fits,
                "preferred_lengths": prefs.preferred_lengths,
                "price_range": prefs.price_range,
            }
            if (
                prefs.preferred_styles
                or prefs.preferred_colors
                or prefs.preferred_categories
                or prefs.preferred_fits
                or prefs.preferred_lengths
                or prefs.price_range
            )
            else None
        )
        ref_profile = context.reference_product_profile or {}
        reference_product_summary = (
            {
                "product_name": ref_profile.get("product_name") or context.reference_product_name,
                "category": ref_profile.get("category_label") or context.active_category_label or None,
                "substyle": ref_profile.get("substyle") or context.active_substyle or None,
                "top_type": ref_profile.get("top_type") or None,
                "length": ref_profile.get("length") or None,
                "fit": ref_profile.get("fit") or None,
                "material": ref_profile.get("material") or None,
                "materials": ref_profile.get("materials") or None,
                "silhouettes": ref_profile.get("silhouette_labels") or None,
                "product_line": ref_profile.get("product_line") or None,
                "design_summary": ref_profile.get("design_excerpt") or ref_profile.get("summary") or None,
                "summary": ref_profile.get("summary") or None,
            }
            if (ref_profile or context.reference_product_name)
            else None
        )
        user_payload_dict = {
            "question": context.original_message,
            "conversation_intent": context.conversation_intent,
            "clarify_topic": context.clarify_topic or None,
            "price_filter": context.price_filter,
            "active_category": context.active_category_label or None,
            "active_substyle": context.active_substyle or None,
            "reference_product": reference_product_summary,
            "usage_context": user_usage_context or None,
            "category_exhausted": context.category_exhausted,
            "must_have_constraints": context.must_have_constraints,
            "constraints_unmatched": context.constraints_unmatched,
            "excluded_products": context.excluded_product_names,
            "personalization_mode": personalization_mode,
            "context_signals": prefs.context_signals or None,
            "avoided_traits": prefs.avoided_traits or None,
            "has_body_profile": prefs.has_body_profile,
            "user_body_profile": user_body_profile,
            "user_style_preferences": user_style_preferences,
            "is_vague_query": context.is_vague_query,
            "is_accessory_request": context.is_accessory_request,
            "missing_dimensions": prefs.missing_dimensions,
            "active_products_in_conversation": context.active_product_names,
            "rewritten_query": context.rewritten_query,
            "rewritten_queries": context.rewritten_queries,
            "matched": context.matched,
            "qdrant_results": retrieved_payload,
        }
        if context.is_accessory_request:
            active_items = [
                item for item in retrieved_payload if item["is_active_in_conversation"]
            ] or retrieved_payload[:1]
            user_payload_dict["accessory_context"] = _build_accessory_context(context, active_items)
        user_payload = json.dumps(user_payload_dict, ensure_ascii=False)

        messages = [
            {
                "role": "assistant" if item["role"] in ("assistant", "bot", "model") else "user",
                "content": item["text"],
            }
            for item in context.history
        ]
        messages.append({"role": "user", "content": user_payload})

        is_pairing_existing = (
            _is_pairing_with_existing_garment(context)
            and context.conversation_intent in ("new_search", "alternative")
            and bool(context.retrieved_items)
            and not context.is_accessory_request
            and not context.category_exhausted
        )
        system_prompt = CHAT_SYSTEM_PROMPT
        if context.conversation_intent == "compare":
            system_prompt = (
                f"{system_prompt}\n\n"
                "CHẾ ĐỘ SO SÁNH / TƯ VẤN KHI KHÁCH PHÂN VÂN (QUAN TRỌNG):\n"
                "Khách hàng đang so sánh hoặc phân vân, lưỡng lự giữa các sản phẩm đã được tư vấn (hoặc các mẫu/màu trong ảnh). "
                "Hãy thực hiện đúng các bước sau:\n"
                "- Gọi tên đầy đủ, chính xác từng sản phẩm/mẫu/màu đang được cân nhắc theo thứ tự rõ ràng.\n"
                "- Với **từng sản phẩm**, hãy trình bày tách bạch và rõ ràng:\n"
                "  * **Ưu điểm**: điểm mạnh nổi bật về phom dáng, chất liệu, màu sắc, phong cách, mức giá hoặc độ ứng dụng.\n"
                "  * **Khuyết điểm (điểm cần cân nhắc)**: nêu một cách tinh tế, khách quan, lịch sự (dựa trên dữ liệu `qdrant_results` nếu có, không tự bịa).\n"
                "- **BẮT BUỘC gắn chặt phần phân tích ưu/khuyết điểm với đúng nhu cầu và mục đích sử dụng của khách hàng** "
                "(dịp mặc, môi trường đi làm/đi chơi/dự tiệc, sự thoải mái, tôn dáng, thời tiết, ngân sách...). "
                "Nếu khách chưa nêu rõ mục đích sử dụng, hãy đối chiếu theo các hoàn cảnh mặc phổ biến nhất của từng mẫu và hỏi nhẹ thêm mục đích chính để chốt giúp khách.\n"
                "- Kết luận rõ ràng, nhẹ nhàng: **nên chọn sản phẩm nào cho nhu cầu nào** (hoặc mẫu nào phù hợp nhất với mục đích khách đã nêu và lý do).\n"
                "- TUYỆT ĐỐI KHÔNG gợi ý thêm sản phẩm mới của cửa hàng."
            )
        elif context.conversation_intent == "clarify":
            cat_note = (
                f" (đang trong ngữ cảnh sản phẩm **{context.active_category_label}**)"
                if context.active_category_label
                else ""
            )
            system_prompt = (
                f"{system_prompt}\n\n"
                "CHẾ ĐỘ LÀM RÕ / HỖ TRỢ THÔNG TIN (QUAN TRỌNG):\n"
                f"Khách hàng đang ở bước hỏi thông tin hoặc yêu cầu lọc chưa có giá trị cụ thể (`clarify_topic`: `{context.clarify_topic}`){cat_note}.\n"
                "- **TUYỆT ĐỐI KHÔNG** gợi ý, liệt kê hay nhắc tên bất kỳ sản phẩm nào của cửa hàng.\n"
                "- Hãy trả lời ngắn gọn, tự nhiên, đúng trọng tâm theo `clarify_topic`:\n"
                "  * `body_profile`: khách đang nhờ tư vấn trang phục cá nhân hóa nhưng CHƯA có thông tin vóc dáng / tiêu chuẩn cá nhân. Hãy mở đầu thật thân thiện (ghi nhận loại trang phục hoặc dịp mặc nếu khách đã nêu; nếu khách có gửi kèm ảnh, hãy ghi nhận ngắn gọn loại trang phục và màu sắc chính trong ảnh), rồi hỏi khéo khách chia sẻ: **chiều cao, cân nặng (hoặc số đo 3 vòng)**, **dáng người** (đồng hồ cát / quả lê / quả táo / hình chữ nhật / tam giác ngược), **tông da** và **điểm muốn che / tiêu chuẩn riêng** (nếu có) trước khi bắt đầu tư vấn; TUYỆT ĐỐI KHÔNG gợi ý sản phẩm nào ở lượt này; kèm `<<QUICK_REPLIES>>[\"Gợi ý luôn không cần số đo\"]<</QUICK_REPLIES>>`.\n"
                "  * `occasion`: ghi nhận tự nhiên loại trang phục khách vừa chọn (nếu có `active_category`), rồi CHỈ hỏi ĐÚNG 1 CÂU ngắn gọn về **hoàn cảnh / dịp sử dụng trang phục** (đi làm, đi chơi, dự tiệc, mặc hằng ngày...) để tư vấn sát nhất; TUYỆT ĐỐI KHÔNG gợi ý sản phẩm nào ở lượt này; kèm `<<QUICK_REPLIES>>[\"Đi làm / Công sở\", \"Đi chơi / Cafe\", \"Dự tiệc\", \"Mặc hằng ngày\"]<</QUICK_REPLIES>>`.\n"
                "  * `budget`: hỏi khách muốn lọc trong tầm giá nào (kèm `<<QUICK_REPLIES>>[\"Dưới 500k\", \"500k - 1 triệu\", \"Trên 1 triệu\"]<</QUICK_REPLIES>>`).\n"
                "  * `measurement`: mời khách nhắn chiều cao, cân nặng (hoặc số đo) để chọn size chuẩn, kèm `<<QUICK_REPLIES>>[]<</QUICK_REPLIES>>`.\n"
                "  * `category_choice`: khách đang phân vân hoặc nêu lựa chọn giữa nhiều loại trang phục (vd: chân váy hoặc quần, đầm hay set bộ...). Hãy hỏi ngắn gọn xem khách muốn mua/xem loại nào trước để Selene tư vấn sát nhất; TUYỆT ĐỐI KHÔNG gợi ý sản phẩm nào ở lượt này; đưa đúng các loại trang phục khách đang cân nhắc (kèm \"Gợi ý cả hai\" nếu phù hợp) vào `<<QUICK_REPLIES>>`.\n"
                "  * `color` / `material` / `style` / `fit_length`: hỏi lại tiêu chí tương ứng và đưa đúng 2–4 lựa chọn thuộc tiêu chí đó trong `<<QUICK_REPLIES>>`.\n"
                "  * `style_refresh`: khách muốn **thay đổi / làm mới phong cách** nhưng chưa nêu rõ phong cách mới hay loại trang phục cụ thể. Hãy đồng cảm và hào hứng đồng hành như một stylist riêng: nếu đã có `user_style_preferences` / `user_body_profile` / ngữ cảnh trước đó, hãy lồng ghép khéo léo một chi tiết thật tự nhiên (vd: nhận xét nhẹ gu quen thuộc hoặc vóc dáng của khách để tạo cảm giác được thấu hiểu, tuyệt đối không nói lộ liễu kiểu 'hệ thống thấy bạn hay mua'); rồi CHỈ hỏi ĐÚNG 1 CÂU ngắn gọn xem khách muốn thử **hướng phong cách mới nào**; kèm `<<QUICK_REPLIES>>[\"Năng động trẻ trung\", \"Thanh lịch tối giản\", \"Nữ tính dịu dàng\", \"Cá tính\"]<</QUICK_REPLIES>>`.\n"
                "  * `size_guide`: trình bày rõ bảng size chuẩn của Selene và mời khách gửi số đo nếu cần tư vấn, kèm `<<QUICK_REPLIES>>[]<</QUICK_REPLIES>>`.\n"
                "  * `policy`: trả lời chính xác, rõ ràng, thân thiện dựa trên mục **Chính sách chính thức của cửa hàng Selene** ở trên (đổi trả & hoàn tiền, thanh toán, hủy đơn hàng). Nếu câu hỏi thuộc nội dung chưa có trong chính sách trên, cần tra cứu/xử lý đơn hàng cụ thể hoặc chưa rõ: KHÔNG tự bịa, hãy thông báo lịch sự rằng Selene xin phép chuyển sang **nhân viên hỗ trợ Selene** và thêm thẻ `<<HANDOFF_TO_STAFF>>` ở cuối câu trả lời; kèm `<<QUICK_REPLIES>>[]<</QUICK_REPLIES>>`.\n"
                "  * `general_advice`: trả lời ngắn gọn, hữu ích đúng câu hỏi chung (nếu chưa rõ hoặc cần nhân viên kiểm tra, chuyển sang nhân viên kèm `<<HANDOFF_TO_STAFF>>`), kèm `<<QUICK_REPLIES>>[]<</QUICK_REPLIES>>`."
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
                "Khách hàng đang muốn được gợi ý phụ kiện đi kèm. Hãy đóng vai stylist riêng của Selene và BẮT BUỘC đọc kỹ 2 nguồn thông tin sau:\n"
                "1. **Mô tả trang phục**: đọc kỹ `accessory_context.customer_outfit_description` (nếu khách tự mô tả trang phục), "
                "hình ảnh đính kèm (nếu có), lịch sử hội thoại, và toàn bộ `description` + thuộc tính (`colors`, `length`, `fit`, `styles`, `category`) "
                "của sản phẩm trong `accessory_context.active_products` / `qdrant_results` (kiểu dáng, cổ áo, độ dài, phom dáng, màu sắc, chất liệu, họa tiết).\n"
                "2. **Bối cảnh sử dụng trang phục**: đọc kỹ `accessory_context.usage_context`, câu hỏi hiện tại và lịch sử hội thoại "
                "(dịp mặc: đi làm công sở, phỏng vấn, dự tiệc/tiệc cưới, tiệc tối, sự kiện, đi chơi/cafe/dạo phố, du lịch/đi biển/ngoài trời, đi học...; "
                "thời điểm sáng/tối, không gian trong nhà/ngoài trời, thời tiết, phong cách mong muốn).\n"
                "- Nếu CHƯA có bất kỳ mô tả trang phục nào (không có sản phẩm đang tư vấn, không có mô tả từ khách, không có ảnh): "
                "hãy hỏi ngắn gọn khách chia sẻ mô tả trang phục và bối cảnh sử dụng để gợi ý chuẩn nhất.\n"
                "- Khi đã có mô tả trang phục: mở đầu nhắc tự nhiên đúng trang phục (in đậm `**TÊN SẢN PHẨM**` nếu là sản phẩm của shop, "
                "hoặc tóm tắt bộ trang phục khách mô tả) **cùng bối cảnh sử dụng** (nếu đã có) để nối mạch hội thoại.\n"
                "- Gợi ý phụ kiện hài hòa với **cả đặc điểm trang phục lẫn bối cảnh sử dụng** theo các nhóm:\n"
                "  * **Trang sức**: khuyên tai, dây chuyền, vòng tay, nhẫn (chọn kiểu dáng & tông vàng/bạc/ngọc trai hợp cổ áo, chất liệu và độ trang trọng của bối cảnh).\n"
                "  * **Giày / Dép**: giày cao gót, sandal quai mảnh, loafer, boots hoặc sneaker (nêu rõ kiểu dáng, độ cao gót & màu sắc hợp độ dài váy/quần và hoàn cảnh di chuyển).\n"
                "  * **Túi xách**: clutch, túi kẹp nách, túi mini hoặc tote (phom dáng, kích thước & tông màu phù hợp trang phục và tính chất buổi đi làm/đi chơi/dự tiệc).\n"
                "  * **Nón / Mũ**: chỉ gợi ý mẫu phù hợp khi bối cảnh hợp lý (du lịch, đi biển, dạo phố ngoài trời); nếu bối cảnh trang trọng trong nhà/tiệc tối thì nêu rõ nên lược bỏ để tổng thể tinh tế.\n"
                "  * **Mắt kính**: chỉ gợi ý mẫu phù hợp khi bối cảnh ban ngày/ngoài trời/du lịch; nếu buổi tối/tiệc trong nhà thì nêu rõ có thể bỏ qua.\n"
                "- Mỗi gạch đầu dòng trình bày ngắn gọn và giải thích rõ vì sao món phụ kiện đó tôn lên bộ trang phục trong đúng bối cảnh sử dụng.\n"
                "- Nếu khách mới chỉ mô tả trang phục mà CHƯA nêu bối cảnh sử dụng, vẫn gợi ý phụ kiện theo mô tả trang phục và cuối câu hỏi nhẹ thêm dịp/bối cảnh mặc để tinh chỉnh sát hơn.\n"
                "- TUYỆT ĐỐI KHÔNG gợi ý thêm sản phẩm quần áo mới của cửa hàng.\n"
                "- Quy tắc `<<QUICK_REPLIES>>`: KHÔNG lặp lại nút `\"Gợi ý phụ kiện đi kèm\"`; "
                "nếu `accessory_context.has_active_product` là `true` hãy gợi ý bước tiếp theo như `[\"Tư vấn chọn size mẫu này\", \"Lên đơn mẫu này\", \"Xem mẫu khác nhé\"]`; "
                "nếu `accessory_context.has_active_product` là `false` (trang phục khách tự mô tả), KHÔNG gợi ý chọn size/lên đơn mẫu này (nếu vừa hỏi thêm bối cảnh mặc thì gợi ý các dịp mặc như `[\"Đi làm / Công sở\", \"Đi chơi / Cafe\", \"Dự tiệc\", \"Du lịch / Đi biển\"]`, ngược lại trả về `[]`)."
            )
        elif is_pairing_existing:
            cat_lower = (context.active_category_label or "trang phục phù hợp").lower()
            season_hint = _upcoming_season_hint()
            if user_usage_context:
                occasion_rule = (
                    f"  * Gắn sát với hoàn cảnh khách đã nêu (**{user_usage_context}**) khi giải thích lý do hợp.\n"
                )
            else:
                occasion_rule = (
                    f"  * Khi khách chưa nêu dịp mặc, hãy tư vấn tự nhiên và thân thiện theo dịp/mùa sắp tới "
                    f"(**{season_hint}**), KHÔNG nói thẳng thừng kiểu 'vì bạn chưa nêu hoàn cảnh mặc cụ thể'; "
                    "thay vào đó khéo léo gợi ý trước rồi mời nhẹ khách nhắn thêm nếu muốn phối cho dịp khác.\n"
                )
            system_prompt = (
                f"{system_prompt}\n\n"
                "CHẾ ĐỘ PHỐI ĐỒ VỚI TRANG PHỤC CÓ SẴN CỦA KHÁCH (QUAN TRỌNG):\n"
                f"Khách hàng muốn mua **{cat_lower}** tại Selene để phối cùng trang phục có sẵn của khách.\n"
                "Hãy trả lời đủ 2 phần ngắn gọn, tự nhiên:\n"
                "1. **Phân tích nhẹ trang phục có sẵn của khách**: nhận xét ngắn gọn, thân thiện về kiểu dáng, màu sắc, độ dài/phom dáng dễ thấy; "
                "nếu thiếu thông tin (chất liệu, màu sắc hay phom dáng thực tế) thì **mời nhẹ nhàng, gần gũi** khách chia sẻ thêm để Selene tư vấn sát gu hơn, "
                "tránh diễn đạt cứng nhắc hay quá thẳng thừng.\n"
                f"2. **Gợi ý {cat_lower} đi kèm tại shop & giải thích 2 món phối với nhau sẽ hợp như thế nào**:\n"
                f"  * **CHỈ** gợi ý các mẫu **{cat_lower}** có trong `qdrant_results` "
                f"(TUYỆT ĐỐI KHÔNG gợi ý sai loại trang phục khác).\n"
                "  * Với mỗi mẫu gợi ý (`1. **TÊN SẢN PHẨM**: ...`), nêu rõ **khi phối 2 món với nhau sẽ tạo phong cách gì** "
                "(vd: năng động trẻ trung, lịch sự/thanh lịch, nữ tính dịu dàng, sang trọng...) **và phù hợp với dịp nào**.\n"
                f"{occasion_rule}"
                "  * Cuối câu có thể hỏi nhẹ thêm khách thích mẫu nào hoặc muốn đổi sang dịp mặc khác.\n"
                "  * Quy tắc `<<QUICK_REPLIES>>` PHẢI khớp với câu hỏi cuối: "
                "nếu hỏi khách thích mẫu nào thì đưa các nút như `[\"Lọc theo tầm giá\", \"Xem mẫu khác nhé\"]` "
                "(hoặc nút chọn dịp mặc nếu hỏi dịp mặc); TUYỆT ĐỐI KHÔNG đưa nút tên loại đồ chung chung như `[\"Áo\", \"Chân váy\"]`."
            )
        elif context.images:
            if context.active_category_label:
                cat_lower = context.active_category_label.lower()
                system_prompt = (
                    f"{system_prompt}\n\n"
                    f"Khách hàng có gửi kèm hình ảnh trang phục và đang hỏi tìm/tư vấn **{cat_lower}**.\n"
                    f"- Nếu khách hỏi tìm **{cat_lower}** để phối/mặc cùng trang phục trong ảnh: nhận xét ngắn gọn trang phục trong ảnh, "
                    f"rồi **CHỈ gợi ý các mẫu {cat_lower}** có trong `qdrant_results` phù hợp để kết hợp cùng.\n"
                    f"- **TUYỆT ĐỐI KHÔNG** gợi ý sai loại trang phục khác (không giới thiệu chân váy/đầm/quần nếu khách đang hỏi {cat_lower}).\n"
                    f"- Nếu khách hỏi mẫu giống ảnh: gợi ý tối đa 5 mẫu {cat_lower} giống nhất trong `qdrant_results`."
                )
            else:
                system_prompt = (
                    f"{system_prompt}\n\n"
                    "Khách hàng có gửi kèm hình ảnh trang phục để hỏi shop có mẫu tương tự không. "
                    "Hãy nhận xét ngắn gọn kiểu dáng, màu sắc của trang phục trong ảnh và đối chiếu với `qdrant_results` "
                    "để gợi ý đầy đủ 5 sản phẩm giống nhất hoặc tương tự nhất đang có tại Selene (nếu `qdrant_results` có đủ 5 mẫu; "
                    "nếu ít hơn thì gợi ý hết)."
                )
        elif (
            context.is_vague_query
            and not context.active_category
            and not context.images
        ):
            usage_labels = _extract_usage_labels(context.original_message)
            usage_ack = (
                f"- Khách hàng đã nêu hoàn cảnh sử dụng (**{', '.join(usage_labels)}**), hãy ghi nhận tự nhiên hoàn cảnh đó.\n"
                if usage_labels
                else ""
            )
            system_prompt = (
                f"{system_prompt}\n\n"
                "CHẾ ĐỘ HỎI LÀM RÕ LOẠI QUẦN ÁO (BƯỚC 1 — HỎI LẦN LƯỢT, KHỚP VỚI NÚT GỢI Ý):\n"
                "Câu hỏi hiện tại của khách hàng chưa rõ muốn mua **loại quần áo / trang phục nào**.\n"
                "- **TUYỆT ĐỐI KHÔNG** gợi ý, liệt kê hay tự bịa bất kỳ sản phẩm cụ thể nào.\n"
                f"{usage_ack}"
                "- Hãy trả lời thân thiện, ngắn gọn và **CHỈ hỏi ĐÚNG 1 CÂU về loại quần áo khách muốn mua** "
                "(vd: *\"Bạn đang muốn tìm loại quần áo nào như váy/đầm, áo, quần hay set đồ để Selene dễ tư vấn nhất ạ?\"*).\n"
                "- **TUYỆT ĐỐI KHÔNG** hỏi sang dịp mặc (đi làm/đi chơi/dự tiệc), màu sắc, phong cách hay ngân sách ở lượt này "
                "(hoàn cảnh sử dụng sẽ được hỏi ở lượt tiếp theo để tin nhắn luôn khớp 100% với nút gợi ý).\n"
                "- Dòng cuối cùng BẮT BUỘC trả về `<<QUICK_REPLIES>>[\"Váy / Đầm\", \"Áo\", \"Quần\", \"Set đồ\"]<</QUICK_REPLIES>>`."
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
            alt_usage_context = user_usage_context
            if not alt_usage_context:
                alt_usage_labels = _extract_alternative_usage_labels(
                    context.original_message,
                    context.history,
                    context.active_category,
                )
                if alt_usage_labels:
                    alt_usage_context = alt_usage_labels[0]
                    user_usage_context = alt_usage_context
            alt_constraints: list[str] = []
            alt_colors = (context.explicit_override_traits or {}).get("colors") or []
            if alt_colors:
                alt_constraints.append(f"màu sắc đang tư vấn: {', '.join(alt_colors)}")
            if alt_usage_context:
                alt_constraints.append(f"hoàn cảnh mặc: {alt_usage_context}")
            constraint_note = ""
            if alt_constraints:
                constraint_str = "; ".join(alt_constraints)
                if context.color_constraint_unmatched and alt_colors:
                    color_str = ", ".join(alt_colors)
                    constraint_note = (
                        f" Đặc biệt, khách đang giữ yêu cầu ({constraint_str}), nhưng hiện tại `qdrant_results` "
                        f"KHÔNG CÒN thêm mẫu {cat_lower} nào khác có màu {color_str}. "
                        f"BẮT BUỘC phải nói rõ với khách rằng Selene hiện chưa có thêm mẫu {cat_lower} màu {color_str} khác ngoài các mẫu đã giới thiệu, "
                        f"trước khi gợi ý nhẹ nhàng các màu thay thế gần nhất trong `qdrant_results` (tuyệt đối không nói nhầm mẫu màu khác là màu {color_str})."
                    )
                else:
                    constraint_note = (
                        f" Đặc biệt, BẮT BUỘC bám sát đúng ngữ cảnh/tiêu chí ngay trước đó ({constraint_str}): "
                        "ưu tiên tuyệt đối các sản phẩm khớp đúng màu sắc/hoàn cảnh này trong `qdrant_results`; "
                        "CHỈ gợi ý mẫu khác màu nếu `qdrant_results` không còn mẫu nào khớp màu đang tư vấn (và phải nói rõ cho khách biết trước khi gợi ý màu thay thế)."
                    )
            system_prompt = (
                f"{system_prompt}\n\n"
                f"LƯU Ý NGỮ CẢNH BẮT BUỘC: Khách hàng đang muốn xem các mẫu {cat_lower} khác nối tiếp lượt trước. "
                f"Hãy mở đầu nối mạch đúng loại trang phục (vd: 'Selene gợi ý thêm cho bạn một số mẫu {cat_lower} khác:') "
                f"và CHỈ giới thiệu các mẫu có trong `qdrant_results`, KHÔNG lặp lại các mẫu trong `excluded_products`.{constraint_note}"
            )
        elif (
            context.conversation_intent == "new_search"
            and context.retrieved_items
            and (context.explicit_override_traits or {}).get("colors")
        ):
            active_colors = (context.explicit_override_traits or {}).get("colors") or []
            color_str = ", ".join(active_colors)
            cat_lower = (context.active_category_label or "trang phục").lower()
            if context.color_constraint_unmatched:
                system_prompt = (
                    f"{system_prompt}\n\n"
                    f"LƯU Ý QUAN TRỌNG VỀ MÀU SẮC: Khách hàng đang yêu cầu màu {color_str}, "
                    f"nhưng hiện tại trong `qdrant_results` KHÔNG CÓ mẫu {cat_lower} nào khớp màu {color_str}. "
                    f"BẮT BUỘC phải nói rõ cho khách biết Selene hiện chưa có sẵn mẫu {cat_lower} màu {color_str}, "
                    "trước khi gợi ý các tông màu thay thế gần nhất có trong `qdrant_results`."
                )
            else:
                system_prompt = (
                    f"{system_prompt}\n\n"
                    f"LƯU Ý NGỮ CẢNH BẮT BUỘC: Khách hàng đang giữ yêu cầu màu {color_str}. "
                    f"BẮT BUỘC bám sát tiêu chí này và CHỈ gợi ý các mẫu khớp màu {color_str} trong `qdrant_results`."
                )
        elif context.conversation_intent == "followup" and context.active_product_names:
            active_list = ", ".join(f"**{name}**" for name in context.active_product_names)
            system_prompt = (
                f"{system_prompt}\n\n"
                "LƯU Ý NGỮ CẢNH BẮT BUỘC (HỎI TIẾP VỀ SẢN PHẨM ĐANG TƯ VẤN):\n"
                f"Khách hàng đang hỏi tiếp trực tiếp về sản phẩm {active_list} "
                "(đánh dấu `is_active_in_conversation: true` trong `qdrant_results`).\n"
                "- **BẮT BUỘC trả lời trực diện về đúng sản phẩm đang tư vấn trước tiên**: "
                "giải đáp chân thành, khách quan câu hỏi của khách (liệu có hợp/vừa không, tăng/giảm cân, "
                "khuyết điểm cơ thể như bắp đùi/bụng/vai, chọn size, màu sắc, chất liệu...) dựa trên đúng mô tả, "
                "phom dáng, độ dài và bảng size/tồn kho thực tế của sản phẩm đó.\n"
                "- Nếu khách chỉ nêu mức thay đổi cân nặng tương đối (vd: 'mới tăng 7kg') mà chưa có cân nặng/số đo hiện tại, "
                "hãy giải thích rõ và mời khách chia sẻ cân nặng/chiều cao (hoặc số đo) hiện tại để Selene đối chiếu size chuẩn nhất.\n"
                "- Nếu kiểu dáng của sản phẩm đang tư vấn (vd: quần ngắn/short) có thể chưa tối ưu cho khuyết điểm khách lo ngại, "
                "hãy chia sẻ thẳng thắn, tinh tế về ưu/nhược điểm khi mặc mẫu đó, sau đó **gợi ý nhẹ nhàng** xem khách có muốn "
                "chuyển sang kiểu che khuyết điểm tốt hơn (như set bộ quần dài ống suông hoặc chân váy/đầm dáng midi) không — "
                "**TUYỆT ĐỐI KHÔNG** tự ý chuyển đề tài hay liệt kê tràn lan sản phẩm khác khi khách chưa yêu cầu đổi mẫu."
            )

        if (
            context.must_have_constraints
            and context.conversation_intent in ("new_search", "alternative")
            and not context.is_accessory_request
            and not context.category_exhausted
        ):
            constraints_str = ", ".join(context.must_have_constraints)
            if context.constraints_unmatched:
                system_prompt = (
                    f"{system_prompt}\n\n"
                    f"CẢNH BÁO ĐỐI CHIẾU YÊU CẦU BẮT BUỘC: Khách hàng đang yêu cầu cụ thể ({constraints_str}), "
                    "nhưng hệ thống tìm kiếm đánh giá các mẫu còn lại trong `qdrant_results` KHÔNG khớp chắc chắn với yêu cầu này.\n"
                    "- BẮT BUỘC đọc kỹ `product_name`, `materials` và `description` của từng mẫu trong `qdrant_results`.\n"
                    "- Nếu thực sự không có mẫu nào khớp đúng yêu cầu trên: BẮT BUỘC thông báo rõ ràng, lịch sự ở câu mở đầu "
                    f"rằng Selene hiện chưa có (hoặc chưa có thêm) mẫu đáp ứng đúng tiêu chí **{constraints_str}**, "
                    "TUYỆT ĐỐI KHÔNG gọi nhầm sản phẩm khác chất liệu/kiểu dáng thành tiêu chí khách hỏi. "
                    "Chỉ giới thiệu tối đa 1–2 mẫu gần nhất trong `qdrant_results` nếu hữu ích và phải nêu rõ đó là phương án thay thế cùng chất liệu/kiểu dáng thực tế từ `description`."
                )
            else:
                system_prompt = (
                    f"{system_prompt}\n\n"
                    f"LƯU Ý ĐỐI CHIẾU MÔ TẢ BẮT BUỘC: Khách hàng đang yêu cầu cụ thể ({constraints_str}).\n"
                    "- Trước khi nhắc tên bất kỳ sản phẩm nào trong `qdrant_results`, BẮT BUỘC kiểm tra `product_name`, `materials` và `description` "
                    "để đảm bảo sản phẩm đó thực sự đáp ứng tiêu chí trên.\n"
                    "- Bỏ qua những mẫu không khớp trong `qdrant_results` (không cần cố liệt kê đủ 5 mẫu); "
                    "nếu không còn mẫu nào thực sự khớp, hãy thành thật báo cho khách biết thay vì gọi sai chất liệu/kiểu dáng của sản phẩm."
                )

        if (
            context.conversation_intent in ("new_search", "alternative")
            and context.retrieved_items
            and not context.is_accessory_request
            and not context.images
            and not is_pairing_existing
            and not context.category_exhausted
            and not user_usage_context
        ):
            system_prompt = (
                f"{system_prompt}\n\n"
                "LƯU Ý KHI CHƯA RÕ MỤC ĐÍCH SỬ DỤNG TRANG PHỤC (QUAN TRỌNG):\n"
                "Khách hàng hiện CHƯA cho biết rõ **mục đích / hoàn cảnh sử dụng trang phục** "
                "(mặc đi làm công sở, đi chơi/cafe, dự tiệc, du lịch hay mặc hằng ngày...).\n"
                "- Vẫn **gợi ý các sản phẩm phù hợp từ `qdrant_results`** như bình thường.\n"
                "- Ở câu hỏi cuối cùng, **BẮT BUỘC ưu tiên hỏi thêm khách về mục đích / hoàn cảnh sử dụng trang phục** "
                "(và có thể kèm nhu cầu/phong cách chung) để tư vấn sát nhất.\n"
                "- **TUYỆT ĐỐI KHÔNG** vội hỏi chọn chi tiết nhỏ (như chọn từng tông màu cụ thể: hồng, xanh, trắng kem..., "
                "hay hỏi sâu từng chi tiết phom dáng/chất liệu) khi còn chưa rõ khách mặc đi đâu.\n"
                "- Trong `<<QUICK_REPLIES>>` ở dòng cuối, ưu tiên đưa các lựa chọn về **mục đích / hoàn cảnh sử dụng** "
                '(vd: `["Đi làm / Công sở", "Đi chơi / Cafe", "Dự tiệc", "Mặc hằng ngày"]`), '
                "KHÔNG đưa các nút chọn chi tiết màu sắc cụ thể."
            )

        if prefs.has_body_profile and context.conversation_intent not in ("chitchat", "order_handoff"):
            if context.conversation_intent == "clarify":
                system_prompt = (
                    f"{system_prompt}\n\n"
                    "HỒ SƠ VÓC DÁNG & TIÊU CHUẨN CÁ NHÂN CỦA KHÁCH HÀNG (ĐÃ LƯU SẴN — DÙNG ĐỂ TRẢ LỜI CHÍNH XÁC):\n"
                    f"{prefs.body_profile_summary}\n"
                    "- Nếu khách hỏi về tông da, dáng người, chiều cao, cân nặng, số đo, size hoặc màu sắc/kiểu dáng hợp với bản thân: trả lời trực tiếp dựa trên đúng thông tin hồ sơ trên, KHÔNG nói rằng Selene chưa có thông tin.\n"
                    "- Nếu `qdrant_results` rỗng ở lượt này, TUYỆT ĐỐI KHÔNG tự bịa sản phẩm."
                )
            else:
                system_prompt = (
                    f"{system_prompt}\n\n"
                    "HỒ SƠ VÓC DÁNG & TIÊU CHUẨN CÁ NHÂN CỦA KHÁCH HÀNG (TRƯỜNG HỢP 2 — ĐÃ CÓ THÔNG TIN, BẮT BUỘC DÙNG ĐỂ TƯ VẤN):\n"
                    f"{prefs.body_profile_summary}\n"
                    "- Mở đầu câu trả lời mang tính cá nhân hóa rõ nét (nhắc khéo vóc dáng, tông da, size gợi ý hoặc mục tiêu đổi phong cách của chính khách thay vì câu mở đầu chung chung như 'Selene gợi ý bạn một số mẫu...').\n"
                    "- Hãy lấy ngay các thông số trên để tư vấn các mẫu phù hợp nhất trong `qdrant_results`.\n"
                    "- Ở mỗi sản phẩm, giải thích ngắn gọn, tự nhiên vì sao mẫu đó tôn dáng / hợp tông da / che khuyết điểm tốt cho khách (tận dụng `personalization_reasons` nếu có) và gợi ý size phù hợp.\n"
                    "- KHÔNG hỏi lại chiều cao, cân nặng, dáng người hay tông da đã có trong hồ sơ."
                )

        if prefs.signal_summary:
            system_prompt = (
                f"{system_prompt}\n\n"
                "Hồ sơ sở thích khách hàng (dùng để cá nhân hóa tự nhiên ở câu mở đầu và lý do chọn từng mẫu, không tự bịa thêm và không nói lộ liễu kiểu soi lịch sử; nếu khách muốn đổi phong cách khác gu cũ thì ưu tiên hướng mới nhưng vẫn giữ điểm tôn dáng hợp với khách):\n"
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
                ai_reply_no_handoff, handoff_requested = _extract_handoff_flag(ai_reply)
                clean_reply, llm_quick_replies = _extract_quick_replies_from_reply(ai_reply_no_handoff)
                if clean_reply:
                    context.reply = clean_reply
                    if handoff_requested:
                        context.handoff_to_staff = True
                        context.handoff_reason = "unclear_or_policy_support"
                        context.retrieved_items = []
                        context.quick_replies = []
                        context.source = "handoff"
                        return context
                    context.source = settings.llm_provider.lower()
                    # Đồng bộ danh sách products trả về với những sản phẩm AI thực sự nhắc tới trong câu trả lời
                    if context.conversation_intent in ("compare", "chitchat", "clarify") or context.is_accessory_request:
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
                        aligned_chips = _align_quick_replies_with_reply(
                            clean_reply,
                            llm_quick_replies,
                            context.conversation_intent,
                            retrieved_items=context.retrieved_items,
                            clarify_topic=context.clarify_topic,
                        )
                        context.quick_replies = _ensure_single_product_accessory_quick_reply(
                            _filter_multi_product_quick_replies(
                                aligned_chips,
                                len(context.retrieved_items),
                            ),
                            len(context.retrieved_items),
                            ai_reply=clean_reply,
                            is_accessory_request=context.is_accessory_request,
                            has_active_product=has_active_product,
                        )
                    else:
                        context.quick_replies = _ensure_single_product_accessory_quick_reply(
                            _filter_multi_product_quick_replies(
                                _build_contextual_quick_replies(
                                    clean_reply,
                                    context.retrieved_items,
                                    context.conversation_intent,
                                    is_accessory_request=context.is_accessory_request,
                                    has_active_product=has_active_product,
                                    clarify_topic=context.clarify_topic,
                                ),
                                len(context.retrieved_items),
                            ),
                            len(context.retrieved_items),
                            ai_reply=clean_reply,
                            is_accessory_request=context.is_accessory_request,
                            has_active_product=has_active_product,
                        )
                    return context
        except Exception as exc:
            logger.error("ResponseWorker LLM error: %r", exc)

        context.reply = _format_fallback_reply(context)
        context.source = "handoff" if context.handoff_to_staff else "qdrant-fallback"
        if (
            context.is_accessory_request
            or context.handoff_to_staff
            or context.conversation_intent in ("compare", "chitchat", "clarify")
            or context.category_exhausted
            or (context.is_vague_query and not context.active_category)
        ):
            context.retrieved_items = []
        elif context.retrieved_items:
            context.retrieved_items = context.retrieved_items[:4]
        if context.handoff_to_staff:
            context.quick_replies = []
            return context
        context.quick_replies = _ensure_single_product_accessory_quick_reply(
            _build_contextual_quick_replies(
                context.reply,
                context.retrieved_items,
                context.conversation_intent,
                is_accessory_request=context.is_accessory_request,
                has_active_product=has_active_product,
                clarify_topic=context.clarify_topic,
            ),
            len(context.retrieved_items),
            ai_reply=context.reply,
            is_accessory_request=context.is_accessory_request,
            has_active_product=has_active_product,
        )
        return context

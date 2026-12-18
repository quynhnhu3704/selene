import asyncio
import json
import logging
import re
from typing import Any

from app.clients.llm_client import LLMClient
from app.core.config import settings
from app.core.prompts import REWRITE_SYSTEM_PROMPT
from app.schemas.context import PipelineContext, UserPreferenceProfile
from app.services.user_preference_service import (
    _COLOR_RULES,
    _FIT_RULES,
    _LENGTH_RULES,
    extract_body_info_from_texts,
)
from app.workers.base import BaseWorker

logger = logging.getLogger(__name__)


_VALID_INTENTS = {
    "compare",
    "followup",
    "alternative",
    "new_search",
    "chitchat",
    "order_handoff",
    "order_confirm",
    "clarify",
}
_SKU_PATTERN = re.compile(r"\b[A-Z]{1,3}\d{3,6}\b")
_BOLD_PRODUCT_PATTERN = re.compile(r"\*\*([^*]{4,90})\*\*")
_LIST_PRODUCT_PATTERN = re.compile(
    r"^\s*(?:\d+[\.\)]\s*|[-*•]\s*)(?:\*\*)?([^:\n*]{4,90}?)(?:\*\*)?\s*(?::|\s-\s*\d|\s\()",
    re.MULTILINE,
)
_REPLY_PRODUCT_PREFIX_PATTERN = re.compile(
    r"^\[Về\s+sản\s+phẩm:\s*([^\]]+)\]",
    re.IGNORECASE,
)
_ORDINAL_PRODUCT_PATTERN = re.compile(
    r"(?:(?:mẫu|cái|bộ|sản\s*phẩm|sp|chiếc)\s*(?:đầu\s*tiên|đầu\b|(?:thứ\s*|số\s*)?([1-9]\d*)(?:\b))|(?:thứ|số)\s*([1-9]\d*)(?:\b))",
    re.IGNORECASE,
)
_ORDINAL_GROUP_PATTERN = re.compile(
    r"(?:"
    r"(?:mẫu|cái|bộ|sản\s*phẩm|sp|chiếc)\s*(?:(?:đầu\s*tiên|đầu\b)|(?:(?:thứ|số)\s*)?[1-9]\d*\b)"
    r"|(?:thứ|số)\s*[1-9]\d*\b"
    r")"
    r"(?:\s*(?:,|và|với|hay|hoặc|&|/)\s*(?:(?:mẫu|cái|bộ|sản\s*phẩm|sp|chiếc)\s*)?(?:(?:đầu\s*tiên|đầu\b)|(?:(?:thứ|số)\s*)?[1-9]\d*\b))*",
    re.IGNORECASE,
)
_FIRST_TWO_PRODUCTS_PATTERN = re.compile(
    r"\b(?:2|hai)\s+(?:mẫu|sản\s*phẩm|sp|cái|bộ)\s+đầu(?:\s*tiên)?\b",
    re.IGNORECASE,
)
_ORDINAL_TOKEN_PATTERN = re.compile(r"đầu\s*tiên|đầu\b|([1-9]\d*)", re.IGNORECASE)
_NON_ORDINAL_NUMBER_SPAN_PATTERN = re.compile(
    r"\b(?:size|sz)\s*\d+\b"
    r"|\b1m\d{1,2}\b"
    r"|\b\d+(?:[.,]\d+)?\s*(?:kg|cm|mm|ký|cân|k|tr|triệu|nghìn|ngàn|đ|vnd|giờ|phút|ngày|tuần|tháng)\b"
    r"|\b(?:eo|ngực|hông|vòng\s*\d|cao|nặng|ngày|tháng|năm|lúc|giờ|tầm|khoảng|dưới|trên)\s*\d+\b"
    r"|\b\d{1,2}\s*/\s*\d{1,2}(?:\s*/\s*\d{2,4})?\b"
    r"|\b\d+\s+(?:mẫu|cái|chiếc|bộ|sản\s*phẩm|sp|áo|quần|váy|đầm|set|màu|size|tầng|lớp|túi|khuy|nút|dây|vòng)\b",
    re.IGNORECASE,
)
_PURE_BARE_ORDINAL_PATTERN = re.compile(
    r"^\s*(?:chọn|lấy|xem|tư\s*vấn|so\s*sánh|phân\s*vân|lưỡng\s*lự|lưng\s*lự|đắn\s*đo|chốt|đặt|mua|về|giữa)?\s*"
    r"([1-9]\d*(?:\s*(?:,|và|với|hay|hoặc|&)\s*[1-9]\d*)*)"
    r"\s*(?:đi|nhé|nha|ạ|nhỉ|nha\s*shop|shop\s*ơi|giúp\s*(?:mình|em|tôi)|với)?\s*[?!.]*$",
    re.IGNORECASE,
)
_ACTION_BARE_ORDINAL_PATTERN = re.compile(
    r"(?:tư\s*vấn(?:\s*(?:kỹ|chi\s*tiết|rõ|thêm)\s*hơn)?(?:\s*(?:về|cho\s*(?:mình|em|tôi)))?"
    r"|so\s*sánh|phân\s*vân(?:\s*giữa)?|lưỡng\s*lự(?:\s*giữa)?|lưng\s*lự(?:\s*giữa)?|đắn\s*đo(?:\s*giữa)?"
    r"|giữa|chọn(?:\s*giúp)?|nên\s+(?:chọn|mặc|lấy)|xem(?:\s*(?:kỹ|chi\s*tiết|rõ|thêm))?|chi\s*tiết|thông\s*tin(?:\s*về)?"
    r"|lấy|chốt(?:\s*đơn)?|lên\s*đơn|đặt(?:\s*(?:mua|hàng))?|mua)\s+"
    r"([1-9]\d*(?:\s*(?:,|và|với|hay|hoặc|&)\s*[1-9]\d*)*)\b",
    re.IGNORECASE,
)
_PAIR_BARE_ORDINAL_PATTERN = re.compile(
    r"\b([1-9]\d*)\s*(?:và|với|hay|hoặc|&)\s*([1-9]\d*)\b",
    re.IGNORECASE,
)


def _extract_ordinal_indices(text: str, total: int) -> list[int]:
    """Extract 0-based product indices referenced in text, including bare numbers like '4', '4 và 5', 'số 4'."""
    if not text or total <= 0:
        return []
    indices: list[int] = []
    seen: set[int] = set()

    def _add_idx(idx: int) -> None:
        if 0 <= idx < total and idx not in seen:
            seen.add(idx)
            indices.append(idx)

    if _FIRST_TWO_PRODUCTS_PATTERN.search(text):
        for idx in range(min(2, total)):
            _add_idx(idx)

    for group_match in _ORDINAL_GROUP_PATTERN.finditer(text):
        span_start = group_match.start()
        prefix = text[max(0, span_start - 6) : span_start]
        if re.search(r"\b(?:2|hai)\s+$", prefix, re.IGNORECASE) and "đầu" in group_match.group(0).casefold():
            continue
        for tok in _ORDINAL_TOKEN_PATTERN.finditer(group_match.group(0)):
            num_str = tok.group(1)
            _add_idx(int(num_str) - 1 if num_str else 0)

    if indices:
        return indices

    # Mask non-ordinal numbers (sizes, weights, heights, prices, dates, quantities) before checking bare numbers
    sanitized = _NON_ORDINAL_NUMBER_SPAN_PATTERN.sub(" ", text)

    pure_match = _PURE_BARE_ORDINAL_PATTERN.match(sanitized)
    if pure_match:
        for num_str in re.findall(r"[1-9]\d*", pure_match.group(1)):
            _add_idx(int(num_str) - 1)
        if indices:
            return indices

    for act_match in _ACTION_BARE_ORDINAL_PATTERN.finditer(sanitized):
        for num_str in re.findall(r"[1-9]\d*", act_match.group(1)):
            _add_idx(int(num_str) - 1)
    if indices:
        return indices

    for pair_match in _PAIR_BARE_ORDINAL_PATTERN.finditer(sanitized):
        n1, n2 = int(pair_match.group(1)), int(pair_match.group(2))
        if 1 <= n1 <= total and 1 <= n2 <= total and n1 != n2:
            _add_idx(n1 - 1)
            _add_idx(n2 - 1)

    return indices

# Canonical category rules aligned with Qdrant product_type values (product_sync_worker.py)
_CATEGORY_CANONICAL_RULES: list[tuple[re.Pattern[str], str, str]] = [
    (
        re.compile(
            r"(?<!\w)(?:set\s*bộ|set\s*đồ|bộ\s*đồ|set\s*vest|set\s*váy|set\s*áo\s*khoác|set\s*áo|set\s*quần|set)(?!\w)",
            re.IGNORECASE,
        ),
        "set_bo",
        "Set bộ",
    ),
    (
        re.compile(
            r"(?<!\w)(?:áo\s*khoác|áo\s*blazer|blazer|áo\s*măng\s*tô|măng\s*tô|áo\s*vest|vest\s*nữ|\bvest\b|áo\s*cardigan|cardigan|áo\s*gile|gile|trench\s*coat|áo\s*jacket|jacket)(?!\w)",
            re.IGNORECASE,
        ),
        "ao_khoac",
        "Áo khoác",
    ),
    (
        re.compile(r"(?<!\w)chân\s*váy(?!\w)", re.IGNORECASE),
        "chan_vay",
        "Chân váy",
    ),
    (
        re.compile(r"(?<!\w)(?:quần\s*áo\s*dài|áo\s*dài)(?!\w)", re.IGNORECASE),
        "quan_ao_dai",
        "Áo dài",
    ),
    (
        re.compile(r"(?<!\w)(?:quần\s*short|quần\s*sooc|quần\s*đùi|quần\s*ngắn)(?!\w)", re.IGNORECASE),
        "quan_short",
        "Quần short",
    ),
    (
        re.compile(
            r"(?<!\w)(?:quần\s*tây|quần\s*âu|quần\s*suông|quần\s*ống\s*rộng|quần\s*jean|quần\s*dài|quần)(?!\w)",
            re.IGNORECASE,
        ),
        "quan_dai",
        "Quần",
    ),
    (
        re.compile(r"(?<!\w)(?:váy\s*đầm|váy\s*liền|đầm|dress|(?<!chân\s)váy)(?!\w)", re.IGNORECASE),
        "dam",
        "Đầm / Váy",
    ),
    (
        re.compile(
            r"(?<!\w)(?:áo\s*sơ\s*mi|sơ\s*mi|áo\s*thun|áo\s*kiểu|áo\s*croptop|croptop|crop\s*top|áo\s*len|áo\s*hai\s*dây|áo\s*trễ\s*vai|áo\s*phông|áo)(?!\s*(?:khoác|vest|măng|dài|blazer|cardigan|gile|jacket)\b)(?!\w)",
            re.IGNORECASE,
        ),
        "ao",
        "Áo",
    ),
]

_NON_PRODUCT_BOLD_PATTERNS = re.compile(
    r"^(?:ưu\s*điểm|nhược\s*điểm|lưu\s*ý|kết\s*luận|gợi\s*ý|size\s*\d+|màu\s+\w+|tất\s*cả|gợi\s*ý\s+mẫu\s+khác)",
    re.IGNORECASE,
)

_NON_SELLABLE_ITEM_PATTERN = re.compile(
    r"(?<!\w)(?:"
    r"phụ\s*kiện|trang\s*sức|khuyên\s*tai|bông\s*tai|dây\s*chuyền|vòng\s*cổ|vòng\s*tay|lắc\s*tay|nhẫn|đồng\s*hồ"
    r"|giày|dép|sandal|boots|sneaker|túi\s*xách|túi|clutch|ví|nón|mũ|mắt\s*kính|kính\s*mát|thắt\s*lưng|khăn\s*choàng"
    r"|nhân\s*viên\s*hỗ\s*trợ(?:\s*selene)?|số\s*điện\s*thoại|địa\s*chỉ\s*nhận\s*hàng"
    r"|mô\s*tả\s*trang\s*phục|bối\s*cảnh\s*sử\s*dụng|tên/mã\s*sản\s*phẩm|size/màu\s*sắc|màu\s*sắc"
    r")(?!\w)",
    re.IGNORECASE,
)


def _is_non_product_label(text: str) -> bool:
    """Return True if a bold/list label is a heading or non-sellable accessory rather than a store garment."""
    cleaned = " ".join((text or "").split()).strip(" :.-")
    if not cleaned:
        return True
    if _NON_PRODUCT_BOLD_PATTERNS.search(cleaned):
        return True
    if extract_primary_category(cleaned)[0]:
        return False
    return bool(_NON_SELLABLE_ITEM_PATTERN.search(cleaned))

_SIMILAR_PRODUCT_HINT_PATTERN = re.compile(
    r"(?:(?:mẫu|kiểu|bộ|set|cái|sp|sản\s*phẩm|đồ)\s*(?:tương\s*(?:tự|đương)|na\s*ná|(?:giống|như)\s*(?:(?:mẫu|bộ|set|cái|sản\s*phẩm|sp)\s*)?(?:này|vậy|thế\s*này|đó|trên|vừa\s*rồi))"
    r"|(?:tìm|gợi\s*ý|tư\s*vấn|xem|cho(?:\s*(?:mình|em|tôi))?|kiếm)\s*(?:thêm\s*)?(?:vài|một\s*(?:vài|số)|nhiều|ít|các)?\s*(?:mẫu|kiểu|bộ|set|cái|sp|sản\s*phẩm)\s*(?:tương\s*(?:tự|đương)|na\s*ná|giống|như\s*(?:này|vậy|thế\s*này|đó)|khác|nữa)"
    r"|(?:cho(?:\s*(?:mình|em|tôi))?)\s*thêm\s*(?:vài|một\s*(?:vài|số)|nhiều|ít)?\s*(?:mẫu|kiểu|bộ|set|cái|sp|sản\s*phẩm)\b"
    r"|\b(?:tương\s*đương|tương\s*tự|na\s*ná)\b"
    r"|\bgiống\s*(?:mẫu|bộ|set|cái|sản\s*phẩm|sp)\s*(?:này|đó|trên|vừa\s*rồi)\b)",
    re.IGNORECASE,
)

_ALTERNATIVE_HINT_PATTERN = re.compile(
    r"(?:tư\s*vấn\s*(?:thêm\s*)?(?:mẫu|kiểu|bộ|cái|sp|sản\s*phẩm)\s*khác"
    r"|(?:cho\s*(?:mình|em|tôi)\s*)?(?:xem|gợi\s*ý|tìm|đổi)\s*(?:thêm\s*)?(?:mẫu|kiểu|bộ|cái|sp|sản\s*phẩm)\s*khác"
    r"|(?:gợi\s*ý|tư\s*vấn|xem|tìm|cho\s*(?:mình|em|tôi)\s*(?:xem|gợi\s*ý))\s*thêm\s*(?:nhiều\s*|vài\s*|một\s*(?:vài|số)\s*)?(?:mẫu|kiểu|bộ|cái|sp|sản\s*phẩm)(?:\s*nào)?(?:\s*nữa)?"
    r"|(?:còn|có)\s*(?:mẫu|kiểu|bộ|cái|sp|sản\s*phẩm)\s*nào\s*(?:khác|nữa|thêm)"
    r"|\bthêm\s*(?:nhiều\s*|vài\s*|một\s*(?:vài|số)\s*)?(?:mẫu|kiểu|bộ|cái|sp|sản\s*phẩm)\s*nữa\b"
    r"|(?:mẫu|kiểu|bộ|cái)\s*(?:nào\s*)?khác\b"
    r"|(?:mẫu|kiểu|bộ|set)\s*tương\s*(?:tự|đương)"
    r"|xem\s*thêm\s*(?:mẫu|kiểu|vài\s*mẫu)"
    r"|chưa\s*ưng|không\s*ưng|không\s*thích|không\s*hợp|chưa\s*hợp"
    r"|(?:mỏng|dày|đắt|cao|ngắn|dài|rộng|chật|ôm|tối|sáng|già|trẻ)\s*quá"
    r"|(?:rẻ|ấm|dày|mát|dài|ngắn|rộng|ôm|tối|sáng|trẻ\s*trung|thanh\s*lịch|đơn\s*giản|nổi\s*bật)\s*hơn"
    r"|màu\s*khác)",
    re.IGNORECASE,
)

_ALTERNATIVE_FILLER_PATTERN = re.compile(
    r"\b(?:tư\s*vấn|gợi\s*ý|cho\s*mình|cho\s*em|cho\s*tôi|xem\s*thêm|xem|tìm|kiếm|đổi|thêm|nhiều|vài|nữa|mẫu|kiểu|bộ|set|cái|sp|sản\s*phẩm|khác|nào|có|còn|không|nhé|nha|nhỉ|đi|ạ|với|giúp\s*mình|giúp\s*em|giúp|mình|em|tôi|muốn|cơ|shop|selene|như\s*này|như\s*vậy|thế\s*này|giống|tương\s*tự|tương\s*đương|na\s*ná|này|đó|vậy)\b",
    re.IGNORECASE,
)

_LEAVE_SET_PATTERN = re.compile(
    r"(?:(?:không|ko|thôi|bỏ)\s*(?:mua|lấy|xem|tìm|kiếm)?\s*set\b"
    r"|mua\s*(?:lẻ|riêng)|bán\s*(?:lẻ|riêng)"
    r"|chỉ\s*(?:mua|lấy|xem|tìm|kiếm)\s*(?:quần|áo|chân\s*váy|váy)"
    r"|(?:đổi|chuyển)\s*sang\s*(?:quần|áo|chân\s*váy|váy|đầm)"
    r"|(?:quần|áo|chân\s*váy)\s*(?:riêng|lẻ)\b)",
    re.IGNORECASE,
)

_SET_COMPONENT_REFINEMENT_RE = re.compile(
    r"(?:(?:kiểu|dáng|mẫu|loại|phần|form|phom|bản)\s+(?:quần\s*(?:dài|ngắn|short|sooc|đùi|ống\s*rộng|ống\s*suông|suông|tây|âu)|chân\s*váy)"
    r"|(?:quần\s*(?:dài|ngắn|short|sooc|đùi|ống\s*rộng|ống\s*suông|suông|tây|âu)|chân\s*váy)\s*(?:cơ|hơn|nhé|nha|đi|chứ|ấy|á|ạ|không)\b"
    r"|(?:muốn|thích|ưng|cần|kiếm|tìm)\s+(?:kiểu|mẫu|dáng|loại)?\s*(?:quần\s*(?:dài|ngắn|short|sooc|đùi|ống\s*rộng|ống\s*suông|suông|tây|âu)|chân\s*váy)(?:\s+(?:cơ|hơn|nhé|nha|đi|chứ|ạ))*\s*[?!.]*$"
    r"|(?:không|ko|chưa)\s*(?:thích|ưng|hợp)\s*(?:quần\s*(?:ngắn|short|sooc|đùi|dài)|chân\s*váy))",
    re.IGNORECASE,
)


def _is_set_component_refinement(cleaned: str, history_cat_key: str, msg_cat_key: str) -> bool:
    """Return True when the customer is refining a component (e.g. long pants/skirt) of the set they are browsing."""
    if history_cat_key != "set_bo" or msg_cat_key not in ("quan_dai", "quan_short", "chan_vay"):
        return False
    if _LEAVE_SET_PATTERN.search(cleaned):
        return False
    return bool(_SET_COMPONENT_REFINEMENT_RE.search(cleaned))

_FOLLOWUP_HINT_PATTERN = re.compile(
    r"(?:^\[Về\s+sản\s+phẩm:"
    r"|^(?:vậy|thế|còn|nếu|nhưng|mà|cho\s+hỏi|hỏi\s+thêm)?\s*(?:nếu\s+)?(?:\d+\s*kg|\d+\s*cm|1m\d{1,2}|size\b|màu\b|giá\b|mẫu\s*(?:này|đó)|cái\s*(?:này|đó)|sản\s*phẩm\s*(?:này|đó)|nó\b)"
    r"|tư\s*vấn\s*(?:kỹ|chi\s*tiết|rõ|thêm)\s*hơn"
    r"|tư\s*vấn\s*chọn\s*size|chọn\s*size\s*giúp|mặc\s*size\s*nào|vừa\s*size\s*nào"
    r"|lên\s*đơn|chốt\s*(?:đơn|mẫu)|đặt\s*(?:hàng|mua)"
    r"|(?:cao\s*1m\d{1,2}|1m\d{1,2}\s*(?:nặng\s*)?\d+\s*kg|\d+\s*kg\s*(?:mặc|vừa|size))"
    r"|(?:tư\s*vấn|gợi\s*ý|hỏi)(?:\s*thêm)?(?:\s*về)?\s*(?:cách\s*)?phối\s*đồ|(?:^|\b)cách\s*phối\s*đồ\b|phối\s*đồ\s*(?:với|cho)\s*(?:mẫu|váy|đầm|áo|quần|set|bộ|chiếc|cái)\s*(?:này|đó|trên)|phối\s*(?:với|cùng)\s*(?:gì|đồ\s*gì)"
    r"|(?:mẫu|cái|bộ|sản\s*phẩm|sp|chiếc)\s*(?:đầu\s*tiên|đầu\b|(?:thứ\s*|số\s*)?[1-9]\d*\b))",
    re.IGNORECASE,
)

_SUITABILITY_FOLLOWUP_PATTERN = re.compile(
    r"(?:(?:mới\s+)?(?:tăng|lên|giảm|sụt)\s*(?:\d+(?:[.,]\d+)?\s*kg|cân)"
    r"|(?:còn|có|liệu\s+có)\s+(?:hợp|ổn|vừa|đẹp|tôn\s*dáng|che\s*(?:được\s*)?khuyết\s*điểm)\b"
    r"|(?:mặc|lên\s*dáng)\s+(?:có\s+)?(?:hợp|ổn|vừa|đẹp|bị\s+lộ|dễ\s+lộ|lộ\s+khuyết\s*điểm)\b"
    r"|(?:sợ|lo|ngại)\s+(?:mặc\s+)?.*?(?:lộ\s+khuyết\s*điểm|chật|rộng|ngắn|dài|thô|béo|mập|lùn|to)\b"
    r"|(?:che|lộ)\s*khuyết\s*điểm\b)",
    re.IGNORECASE,
)

_ACCESSORY_HINT_PATTERN = re.compile(
    r"(?:(?:gợi\s*ý|tư\s*vấn|chọn|phối|mix|kết\s*hợp|mang|đeo|dùng)\s*(?:thêm\s*)?(?:phụ\s*kiện|trang\s*sức|khuyên\s*tai|dây\s*chuyền|vòng\s*tay|giày|sandal|túi\s*xách|clutch|mắt\s*kính|kính\s*mát|nón|mũ)"
    r"|phụ\s*kiện\s*(?:đi\s*kèm|phối\s*cùng|kèm\s*theo|phù\s*hợp|hợp\s*với|nào|gì|cho\b|với\b))",
    re.IGNORECASE,
)

_ACCESSORY_CLARIFICATION_PROMPT_PATTERN = re.compile(
    r"(?=.*phụ\s*kiện).*(?:trang\s*phục|bộ\s*đồ|mô\s*tả|bối\s*cảnh|dịp|hoàn\s*cảnh|mặc\s*đi\s*đâu|tinh\s*chỉnh)",
    re.IGNORECASE,
)

_EXPLICIT_ACTIVE_PRODUCT_REF_PATTERN = re.compile(
    r"(?:^\[Về\s+sản\s+phẩm:"
    r"|(?:mẫu|bộ|set|váy|đầm|áo|quần|sản\s*phẩm|chiếc|cái)\s*(?:này|đó|trên|vừa\s*rồi)"
    r"|(?:mẫu|cái|bộ|sản\s*phẩm|chiếc)\s*(?:đầu\s*tiên|đầu\b|thứ\s*[1-9]\d*|số\s*[1-9]\d*))",
    re.IGNORECASE,
)

_ACCESSORY_CLARIFICATION_NON_ANSWER_PATTERN = re.compile(
    r"(?:tư\s*vấn\s*size|chọn\s*size|lên\s*đơn|chốt\s*đơn|đặt\s*hàng|xem\s*mẫu|tìm\s*mẫu|shop\s*có\s*bán)",
    re.IGNORECASE,
)

_CLOTHING_DESCRIPTOR_PATTERN = re.compile(
    r"(?:màu\s+\w+|trắng|đen|đỏ|xanh|be|kem|nâu|hồng|tím|vàng|pastel|lụa|voan|cotton|linen|ren|tweed|kaki|jean|denim|dáng\s*(?:ngắn|dài|xòe|ôm|suông)|midi|maxi|cổ\s*(?:v|tròn|vuông|lọ|yếm|tim)|tay\s*(?:dài|ngắn|lỡ|phồng)|hai\s*dây|trễ\s*vai|họa\s*tiết|hoa\s*nhí)",
    re.IGNORECASE,
)

_USAGE_CONTEXT_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?:lễ\s*)?tốt\s*nghiệp|ra\s*trường", re.IGNORECASE), "dự lễ tốt nghiệp"),
    (re.compile(r"kỷ\s*yếu|bế\s*giảng|khai\s*giảng", re.IGNORECASE), "chụp kỷ yếu / lễ trường"),
    (re.compile(r"tiệc\s*cưới|đám\s*cưới|ăn\s*hỏi|đính\s*hôn", re.IGNORECASE), "đi tiệc cưới"),
    (re.compile(r"tiệc\s*tối|dạ\s*tiệc|\bgala\b", re.IGNORECASE), "tiệc tối / dạ tiệc"),
    (re.compile(r"dự\s*tiệc|đi\s*tiệc|sự\s*kiện|khai\s*trương|sinh\s*nhật|tất\s*niên|year\s*end|họp\s*lớp|tân\s*gia|thôi\s*nôi|đầy\s*tháng", re.IGNORECASE), "dự tiệc / sự kiện"),
    (re.compile(r"đi\s*chùa|lễ\s*chùa|du\s*xuân|lễ\s*hội|chơi\s*tết|đi\s*tết", re.IGNORECASE), "đi lễ / du xuân"),
    (re.compile(r"phỏng\s*vấn", re.IGNORECASE), "đi phỏng vấn"),
    (re.compile(r"đi\s*làm|công\s*sở|văn\s*phòng|đi\s*họp", re.IGNORECASE), "đi làm / công sở"),
    (re.compile(r"đi\s*chơi|cafe|cà\s*phê|dạo\s*phố|hẹn\s*hò|chụp\s*ảnh|chụp\s*hình", re.IGNORECASE), "đi chơi / cafe / hẹn hò"),
    (re.compile(r"du\s*lịch|đi\s*biển|nghỉ\s*dưỡng|dã\s*ngoại|picnic", re.IGNORECASE), "du lịch / đi biển"),
    (re.compile(r"đi\s*học|đến\s*trường", re.IGNORECASE), "đi học"),
    (re.compile(r"hằng\s*ngày|hàng\s*ngày|thường\s*ngày", re.IGNORECASE), "mặc hằng ngày"),
    (re.compile(r"buổi\s*tối", re.IGNORECASE), "buổi tối"),
    (re.compile(r"buổi\s*sáng|ban\s*ngày", re.IGNORECASE), "ban ngày"),
    (re.compile(r"ngoài\s*trời", re.IGNORECASE), "ngoài trời"),
    (re.compile(r"trong\s*nhà", re.IGNORECASE), "trong nhà"),
    (re.compile(r"trời\s*nắng|mùa\s*hè", re.IGNORECASE), "trời nắng / mùa hè"),
    (re.compile(r"trời\s*lạnh|thu\s*đông|mùa\s*đông", re.IGNORECASE), "trời lạnh / thu đông"),
]

_GENERIC_OCCASION_FALLBACK_PATTERN = re.compile(
    r"(?:đi\s+dự|tham\s+dự|dự\s+lễ)\s+([^,.!?;\n]{2,40})",
    re.IGNORECASE,
)
_GENERIC_OCCASION_STOPWORDS_PATTERN = re.compile(
    r"^(?:đâu|nào|gì|không|nhé|nha|ạ|được|chưa|một\s+dịp)$",
    re.IGNORECASE,
)

_COMPARE_HINT_PATTERN = re.compile(
    r"(?:so\s*sánh"
    r"|phân\s*vân|lưỡng\s*lự|lưng\s*lự|đắn\s*đo|khó\s*chọn|(?:chưa|không)\s*biết\s*(?:nên\s*)?chọn"
    r"|(?:chọn|lấy)\s*(?:1|một)\s*trong\s*(?:2|hai)"
    r"|nên\s+(?:chọn|mặc|lấy)\s+(?:(?:bộ|mẫu|cái|màu|sản\s*phẩm|váy|áo|đầm|quần|chân\s*váy)\s*nào|[1-9]\d*\s+(?:hay|hoặc)\s+[1-9]\d*\b)"
    r"|(?:bộ|mẫu|cái|màu|sản\s*phẩm|váy|áo|đầm|quần|chân\s*váy)\s+nào\s+(?:hợp|đẹp|tốt|ổn|phù\s*hợp)\s*hơn"
    r"|\b[1-9]\d*\s+(?:hay|hoặc|và|với)\s+[1-9]\d*\s+(?:(?:cái|mẫu|sản\s*phẩm)\s+nào\s+)?(?:hợp|đẹp|tốt|ổn|phù\s*hợp|ok)"
    r"|chọn\s+giúp|giữa\s+.+\s+(?:và|với|hay)\s+)",
    re.IGNORECASE,
)

_VAGUE_QUERY_PATTERN = re.compile(
    r"(?:tư\s*vấn\s*(?:(?:cho|giúp)\s*(?:mình|em|tôi)\s*)?(?:một\s*)?(?:bộ\s*)?(?:đồ|trang\s*phục|quần\s*áo)?"
    r"(?:\s*(?:cho|giúp)\s*(?:mình|em|tôi))?(?:\s+(?:đẹp|nhé|nha|ạ|nhỉ|đi|với))*\s*$"
    r"|(?:hôm\s*nay|tuần\s*này|cuối\s*tuần)\s*mặc\s*gì"
    r"|mặc\s*gì\s*(?:đẹp|bây\s*giờ|nhỉ|hôm\s*nay|tuần\s*này|đi\b)"
    r"|shop\s*có\s*(?:đồ|mẫu|quần\s*áo|trang\s*phục)\s*gì"
    r"|gợi\s*ý\s*(?:(?:cho|giúp)\s*(?:mình|em|tôi)\s*)?(?:một\s*(?:vài\s*)?|vài\s*)?(?:mẫu|đồ|trang\s*phục|quần\s*áo)?"
    r"(?:\s*(?:cho|giúp)\s*(?:mình|em|tôi))?(?:\s+(?:đẹp|nhé|nha|ạ|nhỉ|đi|với))*\s*$)",
    re.IGNORECASE,
)

_GENERIC_CLOTHES_SPAN_PATTERN = re.compile(
    r"(?<!\w)quần\s+áo(?!\s+dài)(?!\w)",
    re.IGNORECASE,
)

_GENERIC_GARMENT_PATTERN = re.compile(
    r"(?<!\w)(?:trang\s*phục|trnag\s*phục|trang\s*phuc|quần\s*áo(?!\s+dài)|bộ\s*cánh|outfit"
    r"|đồ\s*(?:đẹp|mới|mặc|đi\s+\w+|nữ|thời\s*trang|gì|nào|hợp)"
    r"|(?:mua|tìm|chọn|xem)\s+(?:một\s+)?(?:bộ\s+)?đồ(?!\s*(?:lót|ngủ|bơi)\b)"
    r"|mẫu\s*(?:đẹp|mới|nào|gì))(?!\w)",
    re.IGNORECASE,
)

_STYLE_CHANGE_REQUEST_RE = re.compile(
    r"(?:thay\s*đổi|đổi|làm\s*mới|f5|cải\s*thiện|thử)\s*(?:lại\s*)?(?:phong\s*cách|gu\s*(?:mặc|thời\s*trang)?|style)",
    re.IGNORECASE,
)

_EXPLICIT_TARGET_STYLE_RE = re.compile(
    r"(?<!\w)(?:cá\s*tính|năng\s*động|trẻ\s*trung|thanh\s*lịch|tối\s*giản|minimal(?:ist)?|"
    r"nữ\s*tính|dịu\s*dàng|bánh\s*bèo|tiểu\s*thư|sang\s*trọng|quyến\s*rũ|trưởng\s*thành|"
    r"công\s*sở|streetwear|vintage|boho|bohemian|sporty|sexy|basic|hàn\s*quốc)(?!\w)",
    re.IGNORECASE,
)

_SHOPPING_INTENT_PATTERN = re.compile(
    r"(?:muốn\s*(?:mua|tìm|chọn|xem|mặc)|cần\s*(?:mua|tìm|chọn|tư\s*vấn)"
    r"|tìm\s*(?:mua|giúp|cho)|tư\s*vấn|gợi\s*ý|chọn\s*(?:giúp|cho)"
    r"|shop\s*có|bên\s*(?:shop|bạn)\s*có|mặc\s*gì"
    r"|cho\s*(?:mình|em|tôi)\s*(?:xem|tìm|chọn)|\bmua\b)",
    re.IGNORECASE,
)


def _is_vague_category_query(cleaned: str, msg_cat_key: str, has_images: bool = False) -> bool:
    """Return True when the customer asks for clothing/outfit advice without specifying a concrete category."""
    if not cleaned or has_images or msg_cat_key:
        return False
    if _VAGUE_QUERY_PATTERN.search(cleaned):
        return True
    if _STYLE_CHANGE_REQUEST_RE.search(cleaned) and not _EXPLICIT_TARGET_STYLE_RE.search(cleaned):
        return True
    return bool(_SHOPPING_INTENT_PATTERN.search(cleaned) and _GENERIC_GARMENT_PATTERN.search(cleaned))


def _is_in_initial_vague_discovery(history: list[dict[str, str]]) -> bool:
    """Return True when the conversation opened with a vague request and no products have been advised yet."""
    if not history:
        return False
    if _extract_recent_products_from_history(history, limit=1):
        return False
    recent_user_msgs = [
        " ".join((item.get("text") or "").split())
        for item in history[-6:]
        if item.get("role") == "user" and (item.get("text") or "").strip()
    ]
    if not recent_user_msgs:
        return False
    first_user_msg = recent_user_msgs[0]
    first_cat_key = extract_primary_category(first_user_msg)[0]
    return _is_vague_category_query(first_user_msg, first_cat_key, has_images=False)

_AFFIRMATIVE_REPLY_PATTERN = re.compile(
    r"^(?:có|vâng|dạ|ok|oke|okay|được|ừ|uh)(?:[\s,!.]*(?:gợi\s*ý|xem|mình\s*muốn\s*xem|giúp\s*mình|nhé|nha|ạ|đi|luôn))*[\s!.]*$",
    re.IGNORECASE,
)

_GREETING_OR_CLOSING_PATTERN = re.compile(
    r"^(?:xin\s*chào|chào(?:\s*shop|\s*bạn|\s*selene)?|hi|hello|hey|cảm\s*ơn(?:\s*shop|\s*bạn|\s*nhiều)?|thanks?|không\s*,?\s*cảm\s*ơn|không\s*cần\s*đâu|tạm\s*biệt|bye)[\s!.,?]*$",
    re.IGNORECASE,
)

_PAIRING_OFFER_PATTERN = re.compile(
    r"phối\s*cùng|mặc\s*cùng|kết\s*hợp|mix\s*đồ|phối\s*đồ",
    re.IGNORECASE,
)

_DECLINE_OR_END_CONSULTATION_PATTERN = re.compile(
    r"(?:không\s*cần(?:\s*(?:đâu|nữa|tư\s*vấn|gợi\s*ý|xem\s*thêm))?"
    r"|thôi\s*(?:không\s*cần|ạ\b|nhé\b|nha\b)"
    r"|không\s*,?\s*cảm\s*ơn"
    r"|không\s*muốn\s*xem\s*thêm"
    r"|(?:đủ|ổn|xong|hết)\s*rồi"
    r"|không\s*còn\s*gì\s*nữa"
    r"|tạm\s*thời\s*vậy\s*thôi"
    r"|để\s*(?:mình|em|tôi)\s*(?:xem\s*thêm|suy\s*nghĩ|cân\s*nhắc)"
    r"|hôm\s*khác\s*(?:mình\s*|em\s*|tôi\s*)?quay\s*lại"
    r"|(?:mình|em|tôi)\s*(?:đặt\s*hàng|mua)\s*rồi"
    r"|tạm\s*biệt|\bbye\b|hẹn\s*gặp\s*lại)",
    re.IGNORECASE,
)

_EXPLICIT_NEW_REQUEST_PATTERN = re.compile(
    r"(?:nhưng\s+(?:cho\s+(?:mình|em|tôi)\s+)?xem|tìm\s+(?:giúp|cho)|gợi\s*ý\s+(?:thêm|cho)|xem\s+(?:thử|mẫu)|tư\s*vấn\s+(?:thêm|về))",
    re.IGNORECASE,
)

_CONSULTATION_KEYWORD_PATTERN = re.compile(
    r"(?:\btìm\b|gợi\s*ý|tư\s*vấn|xem\s*mẫu|\bmua\b|\bđặt\b|\bsize\b|\bgiá\b|\bmàu\b|\bphối\b|phụ\s*kiện"
    r"|mặc\s*đi|công\s*sở|đi\s*làm|đi\s*chơi|dự\s*tiệc|du\s*lịch|đi\s*biển|đi\s*học"
    r"|dáng\s*ngắn|dáng\s*dài|\bphom\b|\bform\b|tông\s*sáng|tông\s*tối|\bpastel\b|ngân\s*sách"
    r"|\d+\s*kg|\d+\s*cm|1m\d)",
    re.IGNORECASE,
)

_CHITCHAT_PATTERN = re.compile(
    r"^(?:"
    r"(?:xin\s*chào|chào(?:\s*(?:shop|bạn|selene|ad|em|anh|chị))?|\bhi\b|\bhello\b|\bhey\b|\balo\b|shop\s*ơi|selene\s*ơi|ad\s*ơi)"
    r"|(?:cảm\s*ơn|cám\s*ơn|thanks?|thank\s*you|\btks\b|\bty\b)(?:\s+(?:shop|bạn|selene|ad|nhiều|nhé|nha|ạ))*"
    r"|chúc\s*(?:shop|bạn|selene).*"
    r"|(?:ok|oke|okay|okie)(?:\s*(?:bạn|shop|nhé|nha|ạ))*"
    r"|(?:ừ|ừm|uh|uhm|vâng|dạ|dạ\s*vâng|rồi\s*ạ|được\s*rồi|hiểu\s*rồi|đã\s*hiểu|mình\s*hiểu\s*rồi)"
    r"|(?:tuyệt\s*vời|đẹp\s*quá|xinh\s*quá|hay\s*quá|tốt\s*quá|dễ\s*thương\s*quá|hihi+|haha+|hehe+|kkk+)"
    r"|bạn\s*(?:tên\s*gì|là\s*ai|là\s*(?:bot|ai)\s*à|có\s*khỏe\s*không)"
    r"|hôm\s*nay\s*bạn\s*thế\s*nào"
    r")[\s!.,?~❤️💕✨😊🙏👍]*$",
    re.IGNORECASE,
)


_ORDER_HANDOFF_EXCLUDE_PATTERN = re.compile(
    r"(?:"
    r"chưa\s*(?:chốt|đặt|mua|lấy|lên\s*đơn)"
    r"|không\s*(?:chốt|đặt|mua|lấy|lên\s*đơn)"
    r"|đừng\s*(?:chốt|đặt|lên\s*đơn)"
    r"|(?:hủy|huỷ)\s*đơn"
    r"|chính\s*sách|hoàn\s*tiền|đổi\s*trả|trả\s*hàng"
    r"|(?:phương|hình)\s*thức\s*thanh\s*toán"
    r"|thanh\s*toán\s*(?:bằng|qua|như\s*thế\s*nào|thế\s*nào|ra\s*sao|gồm)"
    r"|chuyển\s*khoản\s*(?:ngân\s*hàng\s*)?(?:như\s*thế\s*nào|thế\s*nào|ra\s*sao|được\s*không)"
    r"|\bsepay\b|\bvietqr\b"
    r"|thôi\s*(?:không|chưa)"
    r"|(?:đã|mới|vừa)\s*(?:đặt|mua|chốt|lên\s*đơn)"
    r"|(?:đặt\s*hàng|đặt\s*mua|mua|chốt\s*đơn)\s*rồi"
    r"|phí\s*ship|tiền\s*ship"
    r"|ship\s*(?:bao\s*nhiêu|mất\s*mấy|mấy\s*ngày)"
    r"|giao\s*hàng\s*(?:mất\s*mấy|bao\s*lâu|mấy\s*ngày)"
    r"|cách\s*(?:đặt\s*hàng|mua\s*hàng|thanh\s*toán)"
    r"|(?:kiểm\s*tra|tra\s*cứu|xem\s*lại)\s*đơn(?:\s*hàng)?"
    r")",
    re.IGNORECASE,
)

_ORDER_HANDOFF_PATTERN = re.compile(
    r"(?:"
    r"lên\s*đơn|tạo\s*đơn(?:\s*hàng)?"
    r"|(?<!\w)chốt\s*(?:đơn|mẫu|cái|bộ|set|chiếc|sản\s*phẩm|size|màu|luôn|ngay|nhé|nha|ạ|đi|giúp|cho)"
    r"|(?:mình|em|tôi|cho\s*(?:mình|em|tôi))\s*chốt\b"
    r"|đặt\s*(?:đơn|hàng|mua|luôn|ngay|(?:giúp|cho)\s*(?:mình|em|tôi)|(?:mẫu|cái|bộ|set|chiếc|sản\s*phẩm)\s*(?:này|đó|trên|đầu|thứ\s*[1-9]\d*|số\s*[1-9]\d*)|\d+\s*(?:cái|bộ|set|chiếc|mẫu)|size\s*\d+)"
    r"|(?:cho\s*(?:mình|em|tôi)|mình|em|tôi)\s*đặt\s+(?:mẫu|cái|bộ|set|chiếc|em\s*này|\d+)"
    r"|mua\s*(?:luôn|ngay|tất\s*cả|hết|(?:mẫu|cái|bộ|set|chiếc|sản\s*phẩm|em|mấy\s*mẫu|các\s*mẫu|những\s*mẫu)\s+(?:này|đó|trên|kia|đầu|thứ\s*[1-9]\d*|số\s*[1-9]\d*))"
    r"|(?:mình|em|tôi|cho\s*(?:mình|em|tôi))\s*(?:muốn\s*)?lấy\s*(?:tất\s*cả|hết|(?:mẫu|cái|bộ|set|chiếc|sản\s*phẩm|mấy\s*mẫu|các\s*mẫu|những\s*mẫu)\s+(?:này|đó|trên|kia|đầu|thứ\s*[1-9]\d*|số\s*[1-9]\d*)|em\s*này|\d+\s*(?:cái|bộ|set|chiếc|mẫu)|size\s*\d+|màu\s+\w+|luôn|ngay|giúp|cho|nhé|nha|ạ|$)"
    r"|(?<!\w)lấy\s+(?:cái|mẫu|bộ|set|chiếc|áo|váy|đầm|quần|em)\s*(?:này|đó|trên|kia|đầu|thứ\s*[1-9]\d*|số\s*[1-9]\d*)"
    r"|(?<!\w)lấy\b[^.!?]{0,45}\b(?:cho\s*(?:mình|em|tôi)|giúp\s*(?:mình|em|tôi))"
    r"|(?:ship|giao\s*hàng|gửi\s*hàng)\s*(?:cho\s*(?:mình|em|tôi)|giúp\s*(?:mình|em|tôi)|luôn|ngay|(?:mẫu|bộ|cái|set)\s*(?:này|đó))"
    r"|(?:thanh\s*toán|chuyển\s*khoản)\s*(?:luôn|ngay|giúp\s*(?:mình|em|tôi)|nhé|nha|ạ)"
    r")",
    re.IGNORECASE,
)

_SHORT_BUY_INTENT_WITH_HISTORY_PATTERN = re.compile(
    r"^(?:shop\s*ơi[\s,!]*)?(?:mình|em|tôi|cho\s*(?:mình|em|tôi))?\s*(?:muốn\s*)?(?:mua|lấy|đặt)(?:\s*(?:luôn|ngay|hết|tất\s*cả|mấy\s*mẫu\s*(?:này|trên)|các\s*mẫu\s*(?:này|trên)|mẫu\s*(?:này|trên)|nhé|nha|ạ|đi|với|giúp\s*(?:mình|em|tôi)))*[\s!.,?]*$",
    re.IGNORECASE,
)

_ORDER_CONFIRM_PROMPT_MARKER_RE = re.compile(
    r"(?:chuẩn\s*bị\s*lên\s*đơn|cập\s*nhật\s*lại\s*danh\s*sách|bấm\s*xác\s*nhận\s*bên\s*dưới|bỏ\s*bớt\s*/\s*thêm\s*sản\s*phẩm|muốn\s*đặt\s*\d+\s*sản\s*phẩm)",
    re.IGNORECASE,
)
_ORDER_REMOVE_PROMPT_MARKER_RE = re.compile(
    r"(?:muốn\s*bỏ\s*sản\s*phẩm\s*số\s*mấy|nhắn\s*tên\s*hoặc\s*số\s*thứ\s*tự\s*mẫu\s*muốn\s*bỏ)",
    re.IGNORECASE,
)
_ORDER_CONFIRM_YES_RE = re.compile(
    r"^(?:vâng|dạ|ok|oke|okay|đồng\s*ý|xác\s*nhận|đúng\s*rồi|chốt|ừ|uh)"
    r"(?:[\s,!.]*(?:tôi|mình|em)?\s*(?:muốn\s*)?(?:đặt|chốt|lấy|mua|lên\s*đơn)"
    r"(?:\s+\d+\s*sản\s*phẩm(?:\s*trên)?)?"
    r"|[\s,!.]*(?:luôn|ngay|đi|nhé|nha|ạ|giúp\s*(?:mình|em|tôi)))*[\s!.,?]*$",
    re.IGNORECASE,
)
_ORDER_REMOVE_ITEM_RE = re.compile(
    r"(?:bỏ(?:\s*bớt)?|xóa|hủy|không\s*lấy|ko\s*lấy|bớt\b)",
    re.IGNORECASE,
)
_ORDER_KEEP_ONLY_RE = re.compile(
    r"(?:chỉ\s*(?:lấy|mua|đặt|giữ)|giữ\s*lại\s*mỗi)",
    re.IGNORECASE,
)
_ORDER_ADD_ITEM_RE = re.compile(
    r"(?:lấy\s*thêm|mua\s*thêm|đặt\s*thêm|cộng\s*thêm|\bthêm\b)",
    re.IGNORECASE,
)
_HEIGHT_CM_RE = re.compile(r"(?:1\s*m\s*(\d{1,2})|(\d{3})\s*cm)", re.IGNORECASE)
_WEIGHT_KG_RE = re.compile(r"(\d{2,3}(?:[.,]\d)?)\s*kg", re.IGNORECASE)


_EXPLICIT_SEARCH_INTENT_PATTERN = re.compile(
    r"(?:\btìm\b|gợi\s*ý\s*(?:mẫu|đồ|vài|cho)|cho\s*xem|xem\s*(?:mẫu|thêm|thử)|có\s*bán|shop\s*có|còn\s*mẫu\s*nào|\bmua\b)",
    re.IGNORECASE,
)

_BUDGET_FILTER_REQUEST_PATTERN = re.compile(
    r"(?:lọc|chọn|xem)\s*(?:theo\s*)?(?:tầm\s*giá|mức\s*giá|khoảng\s*giá|giá\b|ngân\s*sách)"
    r"|^theo\s+(?:tầm\s*giá|mức\s*giá|khoảng\s*giá|ngân\s*sách)[\s?!.]*$",
    re.IGNORECASE,
)
_BUDGET_RELATIVE_PATTERN = re.compile(r"(?:rẻ|đắt|thấp|cao|tốt)\s*hơn", re.IGNORECASE)

_MEASUREMENT_PREP_PATTERN = re.compile(
    r"(?:để\s*(?:mình|em|tôi)\s*(?:gửi|nhắn|đo)|(?:mình|em|tôi)\s*gửi)\s*số\s*đo",
    re.IGNORECASE,
)
_HAS_MEASUREMENT_VALUE_PATTERN = re.compile(r"(?:\d+\s*(?:kg|cm)|1m\d{1,2})", re.IGNORECASE)

_COLOR_FILTER_REQUEST_PATTERN = re.compile(
    r"(?:lọc|chọn)\s*(?:theo\s*)?(?:màu(?:\s*sắc)?|tông\s*màu)[\s?!.]*$",
    re.IGNORECASE,
)
_MATERIAL_FILTER_REQUEST_PATTERN = re.compile(
    r"(?:lọc|chọn)\s*(?:theo\s*)?(?:chất\s*liệu|chất\s*vải)[\s?!.]*$",
    re.IGNORECASE,
)
_STYLE_FILTER_REQUEST_PATTERN = re.compile(
    r"(?:lọc|chọn)\s*(?:theo\s*)?(?:phong\s*cách|gu\s*thời\s*trang)[\s?!.]*$",
    re.IGNORECASE,
)
_FIT_LENGTH_FILTER_REQUEST_PATTERN = re.compile(
    r"(?:lọc|chọn)\s*(?:theo\s*)?(?:phom\s*dáng|form\s*dáng|kiểu\s*dáng|độ\s*dài)[\s?!.]*$",
    re.IGNORECASE,
)

_SIZE_GUIDE_PATTERN = re.compile(
    r"(?:bảng\s*size|bảng\s*kích\s*thước|cách\s*(?:chọn|tính|xem)\s*size|hướng\s*dẫn\s*chọn\s*size|cách\s*đo\s*(?:số\s*đo|size))",
    re.IGNORECASE,
)
_ACTIVE_ITEM_REF_PATTERN = re.compile(
    r"(?:mẫu\s*này|sản\s*phẩm\s*này|bộ\s*này|cái\s*này|chiếc\s*này|váy\s*này|đầm\s*này|áo\s*này|quần\s*này)",
    re.IGNORECASE,
)
_POLICY_INFO_PATTERN = re.compile(
    r"(?:phí\s*ship|tiền\s*ship|ship\s*bao\s*nhiêu|giao\s*hàng\s*(?:mất|bao\s*lâu)|"
    r"chính\s*sách(?:\s*(?:đổi|trả|hoàn\s*tiền|thanh\s*toán|(?:hủy|huỷ)\s*đơn|bảo\s*hành))?|"
    r"đổi\s*trả|đổi\s*hàng|trả\s*hàng|đổi\s*size|mặc\s*không\s*vừa|không\s*vừa\s*có\s*đổi|"
    r"hàng\s*lỗi|hoàn\s*tiền|bảo\s*hành|"
    r"cách\s*(?:đặt\s*hàng|mua\s*hàng|thanh\s*toán|(?:hủy|huỷ)\s*đơn)|"
    r"(?:phương|hình)\s*thức\s*thanh\s*toán|"
    r"thanh\s*toán\s*(?:bằng|qua|như\s*thế\s*nào|thế\s*nào|ra\s*sao|gồm|cod|ngân\s*hàng|chuyển\s*khoản|qr|vietqr|sepay)|"
    r"chuyển\s*khoản\s*(?:ngân\s*hàng(?:\s*(?:như\s*thế\s*nào|thế\s*nào|ra\s*sao|được\s*không))?|như\s*thế\s*nào|thế\s*nào|ra\s*sao|được\s*không)|"
    r"trả\s*tiền\s*khi\s*nhận\s*hàng|\bsepay\b|\bvietqr\b|\bcod\b|"
    r"(?:hủy|huỷ)\s*đơn(?:\s*hàng)?|tự\s*(?:hủy|huỷ)|"
    r"(?:kiểm\s*tra|tra\s*cứu|xem\s*lại)\s*đơn(?:\s*hàng)?|"
    r"địa\s*chỉ\s*shop|cửa\s*hàng\s*ở\s*đâu|giờ\s*mở\s*cửa|mấy\s*giờ\s*(?:mở|đóng)\s*cửa|"
    r"(?:gặp|chuyển|nói\s*chuyện\s*với|liên\s*hệ)\s*(?:nhân\s*viên|tư\s*vấn\s*viên|cskh|hỗ\s*trợ))",
    re.IGNORECASE,
)
_GENERAL_ADVICE_PATTERN = re.compile(
    r"(?:cách\s*(?:giặt|bảo\s*quản|là|ủi)|bảo\s*quản\s*vải|"
    r"(?:da\s*(?:ngăm|trắng|vàng|bánh\s*mật)|dáng\s*người|vai\s*rộng|bắp\s*tay\s*to|chân\s*ngắn)\s*(?:nên|hợp|mặc)|"
    r"(?:nên\s*mặc|hợp|kiêng|tránh)\s*màu\s*(?:gì|nào))",
    re.IGNORECASE,
)

_PRICE_TOKEN_RE = r"(\d+(?:[.,]\d{3})*(?:[.,]\d+)?)\s*(k|nghìn|ngàn|tr|triệu|đ|vnđ|vnd|đồng)?(?:\s*(\d))?"


def _parse_vn_price_token(num_str: str, unit: str | None, decimal_tail: str | None = None) -> float | None:
    raw = (num_str or "").strip()
    if not raw:
        return None
    u = (unit or "").strip().lower()
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", raw):
        base = float(raw.replace(".", "").replace(",", ""))
    else:
        base = float(raw.replace(",", "."))
    if decimal_tail and u in ("tr", "triệu"):
        base = base + float(f"0.{decimal_tail}")
    if u in ("k", "nghìn", "ngàn"):
        return base * 1000.0
    if u in ("tr", "triệu"):
        return base * 1_000_000.0
    if u in ("đ", "vnđ", "vnd", "đồng"):
        return base
    if base >= 100_000:
        return base
    return None


def _extract_price_filter(text: str) -> dict[str, float] | None:
    """Extract numeric min/max price filter (VND) from a Vietnamese customer message."""
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return None

    # 1. Khoảng giá: "500k - 1 triệu", "từ 500k đến 1tr", "500 - 800k"
    range_match = re.search(
        rf"(?:từ\s+)?{_PRICE_TOKEN_RE}\s*(?:-|–|~|đến|tới)\s*{_PRICE_TOKEN_RE}",
        cleaned,
        flags=re.IGNORECASE,
    )
    if range_match:
        n1, u1, t1, n2, u2, t2 = range_match.groups()
        p2 = _parse_vn_price_token(n2, u2, t2)
        p1 = _parse_vn_price_token(n1, u1 or u2, t1)
        if p1 is not None and p2 is not None:
            low, high = (p1, p2) if p1 <= p2 else (p2, p1)
            return {"min": low, "max": high}

    # 2. Cận trên: "dưới 500k", "< 500k", "tối đa 1 triệu", "không quá 800k"
    upper_match = re.search(
        rf"(?:dưới|<|<=|tối\s*đa|không\s*quá|trở\s*xuống)\s*{_PRICE_TOKEN_RE}",
        cleaned,
        flags=re.IGNORECASE,
    )
    if upper_match:
        val = _parse_vn_price_token(*upper_match.groups())
        if val is not None:
            return {"max": val}

    # 3. Cận dưới: "trên 1 triệu", "> 1tr", "từ 1 triệu trở lên"
    lower_match = re.search(
        rf"(?:trên|>|>=|tối\s*thiểu|ít\s*nhất)\s*{_PRICE_TOKEN_RE}"
        rf"|từ\s*{_PRICE_TOKEN_RE}\s*trở\s*lên",
        cleaned,
        flags=re.IGNORECASE,
    )
    if lower_match:
        groups = lower_match.groups()
        n, u, t = groups[:3] if groups[0] is not None else groups[3:]
        val = _parse_vn_price_token(n, u, t)
        if val is not None:
            return {"min": val}

    # 4. Khoảng xấp xỉ: "tầm 700k", "khoảng 1 triệu"
    approx_match = re.search(
        rf"(?:tầm|khoảng|cỡ)\s*(?:giá\s*)?{_PRICE_TOKEN_RE}",
        cleaned,
        flags=re.IGNORECASE,
    )
    if approx_match:
        val = _parse_vn_price_token(*approx_match.groups())
        if val is not None:
            return {"min": round(val * 0.75, -3), "max": round(val * 1.25, -3)}

    return None


def _detect_clarify_or_info_request(cleaned: str, has_images: bool = False) -> str:
    """Return a clarify topic key when the message should NOT trigger product retrieval."""
    if not cleaned or has_images or _is_order_handoff_message(cleaned):
        return ""

    if (
        _BUDGET_FILTER_REQUEST_PATTERN.search(cleaned)
        and _extract_price_filter(cleaned) is None
        and not _BUDGET_RELATIVE_PATTERN.search(cleaned)
    ):
        return "budget"

    if (
        _MEASUREMENT_PREP_PATTERN.search(cleaned)
        and not _HAS_MEASUREMENT_VALUE_PATTERN.search(cleaned)
        and not _EXPLICIT_SEARCH_INTENT_PATTERN.search(cleaned)
    ):
        return "measurement"

    if _COLOR_FILTER_REQUEST_PATTERN.search(cleaned):
        return "color"
    if _MATERIAL_FILTER_REQUEST_PATTERN.search(cleaned):
        return "material"
    if _STYLE_FILTER_REQUEST_PATTERN.search(cleaned):
        return "style"
    if _FIT_LENGTH_FILTER_REQUEST_PATTERN.search(cleaned):
        return "fit_length"

    has_category = bool(extract_primary_category(cleaned)[0])
    has_search_intent = bool(_EXPLICIT_SEARCH_INTENT_PATTERN.search(cleaned))

    if (
        _SIZE_GUIDE_PATTERN.search(cleaned)
        and not has_category
        and not has_search_intent
        and not _ACTIVE_ITEM_REF_PATTERN.search(cleaned)
    ):
        return "size_guide"

    if _POLICY_INFO_PATTERN.search(cleaned) and not has_category and not has_search_intent:
        return "policy"

    if (
        _GENERAL_ADVICE_PATTERN.search(cleaned)
        and not has_search_intent
        and not _VAGUE_QUERY_PATTERN.search(cleaned)
    ):
        return "general_advice"

    return ""


def _is_order_handoff_message(cleaned: str, history: list[dict[str, str]] | None = None) -> bool:
    """Return True when the customer expresses clear order-closing / checkout intent."""
    if not cleaned:
        return False
    if _ORDER_HANDOFF_EXCLUDE_PATTERN.search(cleaned):
        return False
    if _ORDER_HANDOFF_PATTERN.search(cleaned):
        return True
    if history and _SHORT_BUY_INTENT_WITH_HISTORY_PATTERN.match(cleaned):
        return bool(_extract_recent_products_from_history(history, limit=1))
    return False


def _is_chitchat_message(cleaned: str, has_images: bool = False) -> bool:
    """Return True if the message is normal chitchat, greeting, thanks, or end-of-consultation."""
    if has_images:
        return False
    if not cleaned:
        return True
    # Pure emoji / punctuation without any alphanumeric characters
    if not any(ch.isalnum() for ch in cleaned):
        return True
    if _is_order_handoff_message(cleaned):
        return False

    if _DECLINE_OR_END_CONSULTATION_PATTERN.search(cleaned):
        if not extract_primary_category(cleaned)[0] and not _EXPLICIT_NEW_REQUEST_PATTERN.search(cleaned):
            return True

    if (
        extract_primary_category(cleaned)[0]
        or _FOLLOWUP_HINT_PATTERN.search(cleaned)
        or _ALTERNATIVE_HINT_PATTERN.search(cleaned)
        or _COMPARE_HINT_PATTERN.search(cleaned)
        or _VAGUE_QUERY_PATTERN.search(cleaned)
        or _CONSULTATION_KEYWORD_PATTERN.search(cleaned)
    ):
        return False

    return bool(_CHITCHAT_PATTERN.match(cleaned))


_CATEGORY_CHOICE_CONNECTOR_RE = re.compile(r"\b(?:hoặc|hay)\b|/", re.IGNORECASE)


def _detect_category_choice(cleaned: str) -> bool:
    """Return True when the customer presents an explicit choice between 2+ garment categories."""
    if not cleaned or not _CATEGORY_CHOICE_CONNECTOR_RE.search(cleaned):
        return False
    return len(extract_all_categories(cleaned)) >= 2


def extract_all_categories(text: str) -> list[tuple[str, str]]:
    """Extract distinct non-overlapping canonical (category_key, category_label) pairs in appearance order."""
    if not text:
        return []
    occupied: list[tuple[int, int]] = [
        m.span() for m in _GENERIC_CLOTHES_SPAN_PATTERN.finditer(text)
    ]
    matches: list[tuple[int, str, str]] = []
    seen_keys: set[str] = set()

    for pattern, key, label in _CATEGORY_CANONICAL_RULES:
        for m in pattern.finditer(text):
            start, end = m.span()
            if any(not (end <= s or start >= e) for s, e in occupied):
                continue
            occupied.append((start, end))
            if key not in seen_keys:
                seen_keys.add(key)
                matches.append((start, key, label))

    matches.sort(key=lambda item: item[0])
    return [(key, label) for _, key, label in matches]


def extract_primary_category(text: str) -> tuple[str, str]:
    """Return the first canonical (category_key, category_label) in text, or ('', '')."""
    cats = extract_all_categories(text)
    return cats[0] if cats else ("", "")


_ANCHOR_SUFFIX_RE = re.compile(
    r"^\s*(?:[\wÀ-ỹà-ỹ]+\s+){0,4}(?:này|đó|trong\s*(?:ảnh|hình)|như\s*(?:ảnh|hình)|của\s*(?:mình|em|tôi))",
    re.IGNORECASE,
)
_REQUEST_PREFIX_RE = re.compile(
    r"(?:tìm|kiếm|mua|xem|tư\s*vấn|gợi\s*ý|chọn|mẫu|kiểu|phối\s*(?:thêm|cùng|với)|kết\s*hợp\s*(?:cùng|với)|mặc\s*(?:cùng|với)|hợp\s*(?:với|cùng))\s*(?:[\wÀ-ỹà-ỹ]+\s+){0,2}$",
    re.IGNORECASE,
)
_REQUEST_SUFFIX_RE = re.compile(
    r"^\s*(?:[\wÀ-ỹà-ỹ]+\s+){0,2}(?:nào|gì|phù\s*hợp|hợp|đẹp)",
    re.IGNORECASE,
)


_PAIRING_ANCHOR_PREFIX_RE = re.compile(
    r"(?:phối(?:\s*đồ)?|mix(?:\s*đồ)?|mặc|kết\s*hợp)\s*(?:cùng|với)\s*(?:chiếc|cái|mẫu|em)?\s*$",
    re.IGNORECASE,
)


def extract_requested_category(text: str) -> tuple[str, str]:
    """Return the garment category the customer wants to buy/find (handling pairing sentences like 'chân váy này hợp với áo nào')."""
    cats = extract_all_categories(text)
    if not cats:
        return "", ""
    if len(cats) == 1:
        for pattern, key, _label in _CATEGORY_CANONICAL_RULES:
            if key != cats[0][0]:
                continue
            m = pattern.search(text)
            if m:
                before = text[max(0, m.start() - 35) : m.start()]
                after = text[m.end() : min(len(text), m.end() + 35)]
                if _PAIRING_ANCHOR_PREFIX_RE.search(before) and _ANCHOR_SUFFIX_RE.search(after):
                    return "", ""
                break
        return cats[0]

    scored: list[tuple[int, int, str, str]] = []
    occupied: list[tuple[int, int]] = [
        m.span() for m in _GENERIC_CLOTHES_SPAN_PATTERN.finditer(text)
    ]
    seen_keys: set[str] = set()
    for pattern, key, label in _CATEGORY_CANONICAL_RULES:
        for m in pattern.finditer(text):
            start, end = m.span()
            if any(not (end <= s or start >= e) for s, e in occupied):
                continue
            occupied.append((start, end))
            if key in seen_keys:
                continue
            seen_keys.add(key)
            before = text[max(0, start - 35) : start]
            after = text[end : min(len(text), end + 35)]
            score = 0
            if _REQUEST_PREFIX_RE.search(before):
                score += 2
            if _REQUEST_SUFFIX_RE.search(after):
                score += 2
            if _ANCHOR_SUFFIX_RE.search(after):
                score -= 3
            if key == "set_bo" and _LEAVE_SET_PATTERN.search(text):
                score -= 4
            scored.append((score, -start, key, label))

    if not scored:
        return cats[0]
    # If customer mentions a set plus a component (e.g. "kiếm set mẫu quần dài"), keep set_bo unless set is an anchor/negated
    set_entry = next((item for item in scored if item[2] == "set_bo"), None)
    if (
        set_entry
        and set_entry[0] >= 0
        and not _PAIRING_OFFER_PATTERN.search(text)
        and not _LEAVE_SET_PATTERN.search(text)
    ):
        return set_entry[2], set_entry[3]
    scored.sort(reverse=True)
    if scored[0][0] > 0:
        return scored[0][2], scored[0][3]
    non_anchor = [item for item in scored if item[0] >= 0]
    if non_anchor:
        return non_anchor[0][2], non_anchor[0][3]
    return cats[0]


_NEGATED_OR_UNAVAILABLE_COLOR_CLAUSE_RE = re.compile(
    r"(?:chưa\s+có(?:\s+sẵn)?|không\s+(?:có|thích|ưng|lấy|muốn)|hết\s+hàng|hết)\s+[^.!?\n,;]{0,40}?\b(?:màu\s+)?(?:đen|trắng|kem|be|nude|đỏ|hồng|xanh(?:\s+lá)?|vàng|nâu|xám|ghi|tím|cam)\b",
    re.IGNORECASE,
)
_CHANGE_COLOR_REQUEST_RE = re.compile(
    r"(?:màu\s*khác|tông\s*(?:màu\s*)?khác|đổi\s*màu)",
    re.IGNORECASE,
)


def _extract_colors_from_text(text: str, *, concrete_only: bool = True) -> list[str]:
    """Extract positive color labels from text, ignoring negated or unavailable color clauses."""
    if not text:
        return []
    cleaned = _NEGATED_OR_UNAVAILABLE_COLOR_CLAUSE_RE.sub(" ", text).casefold()
    colors: list[str] = []
    for pattern, label in _COLOR_RULES:
        if concrete_only and label.startswith("Màu"):
            continue
        if re.search(pattern, cleaned) and label not in colors:
            colors.append(label)
    return colors


def _extract_assistant_unavailable_colors(history: list[dict[str, str]]) -> set[str]:
    """Return colors the last assistant turn explicitly stated are unavailable."""
    for item in reversed(history[-6:]):
        if item.get("role") != "assistant":
            continue
        text = item.get("text") or ""
        unavailable: set[str] = set()
        for match in _NEGATED_OR_UNAVAILABLE_COLOR_CLAUSE_RE.finditer(text):
            clause = match.group(0).casefold()
            for pattern, label in _COLOR_RULES:
                if not label.startswith("Màu") and re.search(pattern, clause):
                    unavailable.add(label)
        return unavailable
    return set()


def _extract_assistant_focused_colors(history: list[dict[str, str]]) -> list[str]:
    """Extract a single focused color from product-recommending sentences in the last assistant turn."""
    for item in reversed(history[-6:]):
        if item.get("role") != "assistant":
            continue
        text = item.get("text") or ""
        if not text:
            return []
        sentences = [s.strip() for s in re.split(r"(?<=[.!?\n])\s+", text) if s.strip()]
        rec_sentences = [
            s
            for s in sentences
            if _SKU_PATTERN.search(s) or _BOLD_PRODUCT_PATTERN.search(s)
        ]
        found: list[str] = []
        for s in rec_sentences:
            for c in _extract_colors_from_text(s):
                if c not in found:
                    found.append(c)
        return found if len(found) == 1 else []
    return []


def _extract_recent_user_colors(
    history: list[dict[str, str]],
    active_category: str,
) -> list[str]:
    """Extract positive colors from recent user turns in the same category."""
    for item in reversed(history[-12:]):
        if item.get("role") != "user":
            continue
        text = " ".join((item.get("text") or "").split())
        if not text:
            continue
        cats = extract_all_categories(text)
        if cats and active_category and cats[0][0] != active_category:
            is_set_substyle = (
                active_category == "set_bo"
                and cats[0][0] in ("quan_dai", "quan_short", "chan_vay")
                and not _LEAVE_SET_PATTERN.search(text)
            )
            if not is_set_substyle:
                break
        colors = _extract_colors_from_text(text)
        if colors:
            return colors
    return []


def _extract_recent_user_lengths_and_fits(
    history: list[dict[str, str]],
    active_category: str,
) -> tuple[list[str], list[str]]:
    """Extract explicit length and fit traits from recent user turns in the same category."""
    lengths: list[str] = []
    fits: list[str] = []
    for item in reversed(history[-12:]):
        if item.get("role") != "user":
            continue
        text = " ".join((item.get("text") or "").split())
        if not text:
            continue
        cats = extract_all_categories(text)
        if cats and active_category and cats[0][0] != active_category:
            is_set_substyle = (
                active_category == "set_bo"
                and cats[0][0] in ("quan_dai", "quan_short", "chan_vay")
                and not _LEAVE_SET_PATTERN.search(text)
            )
            if not is_set_substyle:
                break
        lowered = text.casefold()
        if not lengths:
            lengths = [label for pattern, label in _LENGTH_RULES if re.search(pattern, lowered)]
        if not fits:
            fits = [label for pattern, label in _FIT_RULES if re.search(pattern, lowered)]
        if lengths and fits:
            break
    return list(dict.fromkeys(lengths)), list(dict.fromkeys(fits))


def _extract_alternative_usage_labels(
    cleaned: str,
    history: list[dict[str, str]],
    active_category: str,
) -> list[str]:
    """Extract occasion/usage labels from current message, recent same-category user turns, and last assistant turn."""
    labels = _extract_usage_labels(cleaned)
    if labels:
        return labels
    for item in reversed(history[-12:]):
        role = item.get("role")
        text = " ".join((item.get("text") or "").split())
        if not text:
            continue
        if role == "user":
            cats = extract_all_categories(text)
            if cats and active_category and cats[0][0] != active_category:
                is_set_substyle = (
                    active_category == "set_bo"
                    and cats[0][0] in ("quan_dai", "quan_short", "chan_vay")
                    and not _LEAVE_SET_PATTERN.search(text)
                )
                if not is_set_substyle:
                    break
        found = _extract_usage_labels(text)
        if found:
            return found
    return []


def _carry_forward_same_category_traits(
    context: PipelineContext,
    cleaned: str,
    resolved_key: str,
    *,
    prefer_assistant_color: bool = False,
) -> None:
    """Carry forward active color, length, and fit constraints when staying in the same category."""
    if not resolved_key or not context.history:
        return
    if not context.explicit_override_traits.get("colors") and not _CHANGE_COLOR_REQUEST_RE.search(cleaned):
        if prefer_assistant_color:
            assistant_colors = _extract_assistant_focused_colors(context.history)
            if assistant_colors:
                context.explicit_override_traits["colors"] = assistant_colors
        if not context.explicit_override_traits.get("colors"):
            unavailable = _extract_assistant_unavailable_colors(context.history)
            user_colors = [
                c
                for c in _extract_recent_user_colors(context.history, resolved_key)
                if c not in unavailable
            ]
            if user_colors:
                context.explicit_override_traits["colors"] = user_colors

    if not context.explicit_override_traits.get("lengths") or not context.explicit_override_traits.get("fits"):
        hist_lengths, hist_fits = _extract_recent_user_lengths_and_fits(context.history, resolved_key)
        if not context.explicit_override_traits.get("lengths") and hist_lengths:
            context.explicit_override_traits["lengths"] = hist_lengths
        if not context.explicit_override_traits.get("fits") and hist_fits:
            context.explicit_override_traits["fits"] = hist_fits


def _resolve_alternative_context(
    context: PipelineContext,
    cleaned: str,
    resolved_key: str,
) -> tuple[list[str], list[str]]:
    """Carry forward active color, length/fit, and occasion constraints when viewing alternatives."""
    _carry_forward_same_category_traits(
        context,
        cleaned,
        resolved_key,
        prefer_assistant_color=True,
    )
    alt_colors = list(context.explicit_override_traits.get("colors") or [])
    usage_labels = _extract_alternative_usage_labels(cleaned, context.history, resolved_key)
    return alt_colors, usage_labels


def _extract_explicit_traits(text: str) -> dict[str, list[str]]:
    lowered = (text or "").casefold()
    lengths = [label for pattern, label in _LENGTH_RULES if re.search(pattern, lowered)]
    fits = [label for pattern, label in _FIT_RULES if re.search(pattern, lowered)]
    colors = _extract_colors_from_text(text)
    traits: dict[str, list[str]] = {}
    if lengths:
        traits["lengths"] = list(dict.fromkeys(lengths))
    if fits:
        traits["fits"] = list(dict.fromkeys(fits))
    if colors:
        traits["colors"] = colors
    return traits


_NEGATED_BOTTOM_RE = re.compile(
    r"(?:không|ko|chưa|đừng|tránh|bỏ)\s*(?:thích|ưng|muốn|cần|lấy|mặc|phải)?\s*"
    r"(?:quần\s*(?:ngắn|short|sooc|đùi|dài|tây|âu|suông|ống\s*rộng|ống\s*suông)|chân\s*váy)",
    re.IGNORECASE,
)
_EXPLICIT_LONG_PANTS_RE = re.compile(
    r"(?<!\w)(?:quần\s*(?:dài|tây|âu|suông|ống\s*rộng|ống\s*suông|jean\s*dài)|dáng\s*quần\s*dài)(?!\w)",
    re.IGNORECASE,
)
_EXPLICIT_SHORT_PANTS_RE = re.compile(
    r"(?<!\w)(?:quần\s*(?:short|sooc|đùi|ngắn)|dáng\s*quần\s*ngắn)(?!\w)",
    re.IGNORECASE,
)
_EXPLICIT_SKIRT_SUBSTYLE_RE = re.compile(
    r"(?<!\w)(?:chân\s*váy|kiểu\s*váy)(?!\w)",
    re.IGNORECASE,
)


def extract_explicit_substyle(text: str, active_category: str) -> str:
    """Extract explicit bottom/component preference ('quan_dai', 'quan_short', 'chan_vay') from user text."""
    if not text or active_category not in ("set_bo", "quan_dai", "quan_short"):
        return ""
    positive_text = _NEGATED_BOTTOM_RE.sub(" ", text)
    if _EXPLICIT_LONG_PANTS_RE.search(positive_text):
        return "quan_dai"
    if _EXPLICIT_SHORT_PANTS_RE.search(positive_text):
        return "quan_short"
    if active_category == "set_bo" and _EXPLICIT_SKIRT_SUBSTYLE_RE.search(positive_text):
        return "chan_vay"
    return ""


def _resolve_active_substyle(
    cleaned: str,
    history: list[dict[str, str]],
    active_category: str,
) -> str:
    """Resolve active substyle from the current message or recent user turns in the same category."""
    if active_category not in ("set_bo", "quan_dai", "quan_short"):
        return ""
    current = extract_explicit_substyle(cleaned, active_category)
    if current:
        return current
    for item in reversed(history[-10:]):
        if item.get("role") != "user":
            continue
        text = " ".join((item.get("text") or "").split())
        if not text:
            continue
        found = extract_explicit_substyle(text, active_category)
        if found:
            return found
        cats = extract_all_categories(text)
        if cats:
            cat_keys = {k for k, _ in cats}
            same_topic = active_category in cat_keys or (
                active_category == "set_bo"
                and bool(cat_keys & {"quan_dai", "quan_short", "chan_vay"})
                and not _LEAVE_SET_PATTERN.search(text)
            )
            if not same_topic:
                break
    return ""


def _apply_substyle_state(
    context: PipelineContext,
    cleaned: str,
    query_count: int,
) -> None:
    """Carry active_substyle, explicit length override, and substyle query reinforcement into context."""
    substyle = _resolve_active_substyle(cleaned, context.history, context.active_category)
    context.active_substyle = substyle
    if not substyle:
        return

    if substyle == "quan_dai":
        context.explicit_override_traits["lengths"] = ["dai"]
    elif substyle == "quan_short":
        context.explicit_override_traits["lengths"] = ["ngan"]

    if context.conversation_intent not in ("new_search", "alternative") or not context.rewritten_queries:
        return

    if substyle == "quan_dai" and not any(_EXPLICIT_LONG_PANTS_RE.search(q) for q in context.rewritten_queries):
        modifier = _clean_alternative_modifier(cleaned) or cleaned
        if context.active_category == "set_bo":
            extra = f"Set bộ quần dài {modifier}".strip()
            queries = [extra, "Set bộ thiết kế áo và quần dài ống suông", *context.rewritten_queries]
        elif context.active_category == "quan_dai":
            extra = f"Quần dài {modifier}".strip()
            queries = [extra, "Quần dài ống suông cạp cao nữ thiết kế", *context.rewritten_queries]
        else:
            queries = context.rewritten_queries
        context.rewritten_queries = _dedupe_preserve_order(queries, query_count)
        context.rewritten_query = context.rewritten_queries[0]
    elif (
        substyle == "quan_short"
        and context.active_category == "set_bo"
        and not any(_EXPLICIT_SHORT_PANTS_RE.search(q) for q in context.rewritten_queries)
    ):
        modifier = _clean_alternative_modifier(cleaned)
        extra = f"Set bộ quần short ngắn {modifier}".strip()
        queries = [extra, "Set bộ thiết kế áo và quần short ngắn", *context.rewritten_queries]
        context.rewritten_queries = _dedupe_preserve_order(queries, query_count)
        context.rewritten_query = context.rewritten_queries[0]
    elif (
        substyle == "chan_vay"
        and context.active_category == "set_bo"
        and not any(_EXPLICIT_SKIRT_SUBSTYLE_RE.search(q) for q in context.rewritten_queries)
    ):
        queries = ["Set bộ thiết kế áo và chân váy midi", *context.rewritten_queries]
        context.rewritten_queries = _dedupe_preserve_order(queries, query_count)
        context.rewritten_query = context.rewritten_queries[0]


def _dedupe_preserve_order(items: list[str], limit: int | None = None) -> list[str]:
    deduped: list[str] = []
    seen: set[str] = set()
    for item in items:
        normalized = " ".join(str(item).split())
        key = normalized.lower()
        if normalized and key not in seen:
            seen.add(key)
            deduped.append(normalized)
        if limit is not None and len(deduped) >= limit:
            break
    return deduped


_CUSTOMER_OWNED_CONTEXT_RE = re.compile(
    r"(?:có\s*sẵn\s*của\s*bạn|của\s*bạn\s*là|trong\s*(?:ảnh|hình)\s*(?:của\s*bạn\s*)?là|bạn\s*gửi\s*là)\s*$",
    re.IGNORECASE,
)
_CUSTOMER_OWNED_LABEL_RE = re.compile(
    r"(?:của\s*bạn|trong\s*(?:ảnh|hình)|có\s*sẵn|khách\s*gửi)",
    re.IGNORECASE,
)
_POSITIVE_INTEREST_PATTERN = re.compile(
    r"(?:(?:bộ|set|mẫu|cái|chiếc|áo|váy|đầm|quần)\s*(?:này|đó|trên|kia)\s*(?:đẹp|xinh|ưng|thích|ổn|hợp|được|ok|tuyệt)"
    r"|(?:mình|em|tôi)\s*(?:thích|ưng|chọn|kết)\s*(?:bộ|set|mẫu|cái|chiếc|áo|váy|đầm|quần)\s*(?:này|đó|trên|kia)"
    r"|^(?:đẹp\s*(?:nè|quá|lắm|nha|nhỉ)|xinh\s*(?:nè|quá|lắm|nha)|ưng\s*(?:quá|lắm|rồi|mẫu\s*này|bộ\s*này|set\s*này))[\s!.,]*$)",
    re.IGNORECASE,
)
_RETROSPECTIVE_CATEGORY_REF_RE = re.compile(
    r"(?<!\w)(set\s*bộ|set\s*đồ|set|bộ|áo\s*khoác|chân\s*váy|áo\s*dài|quần|đầm|váy|áo)\s+(?:trên\s*kia|trên|kia|đó|trước|lúc\s*nãy|vừa\s*rồi)",
    re.IGNORECASE,
)
_NEGATIVE_INTEREST_PATTERN = re.compile(
    r"(?:không\s*(?:thích|ưng|hợp|lấy|mua|đặt)|ko\s*(?:thích|ưng|hợp|lấy|mua|đặt)"
    r"|chưa\s*(?:ưng|thích|hợp)|bỏ(?:\s*bớt)?|xóa|hủy)",
    re.IGNORECASE,
)
_SINGLE_PRODUCT_INTEREST_FOLLOWUP_RE = re.compile(
    r"(?:(?:mẫu|cái|bộ|set|chiếc|áo|váy|đầm|quần|em)\s*(?:này|đó)"
    r"|tư\s*vấn\s*(?:kỹ|chi\s*tiết)|chọn\s*size|mặc\s*size|vừa\s*size|\bsize\b"
    r"|\d+\s*kg|1\s*m\s*\d{1,2}|\d{3}\s*cm|phụ\s*kiện|phối\s*(?:đồ|cùng|với)|còn\s*(?:màu|size|hàng))",
    re.IGNORECASE,
)
_DEICTIC_THIS_PRODUCT_RE = re.compile(
    r"(?<!\w)(cái|mẫu|bộ|set\s*bộ|set\s*đồ|set|chiếc|chân\s*váy|áo\s*khoác|áo\s*dài|áo|váy|đầm|quần)\s*này\b",
    re.IGNORECASE,
)
_EXPLICIT_ALL_SHOWN_ORDER_RE = re.compile(
    r"(?:(?:lấy|mua|đặt|chốt)\s*(?:hết|tất\s*cả|cả\s*(?:mấy|các|những|\d+)\s*(?:mẫu|cái|bộ|set|chiếc|sản\s*phẩm))|(?:tất\s*cả|hết)\s*(?:mấy|các|những)?\s*(?:mẫu|cái|bộ|set|sản\s*phẩm)\s*(?:này|trên|đó))",
    re.IGNORECASE,
)


def _is_shop_product_bold_candidate(cleaned: str, before_context: str) -> bool:
    """Return True if a **bold** span looks like a real Selene store product, not a customer's own garment."""
    if len(cleaned) < 4 or _is_non_product_label(cleaned):
        return False
    if _CUSTOMER_OWNED_CONTEXT_RE.search(before_context) or _CUSTOMER_OWNED_LABEL_RE.search(cleaned):
        return False
    # Real Selene store products have either a SKU code or predominantly uppercase letters
    if _SKU_PATTERN.search(cleaned):
        return True
    letters = [ch for ch in cleaned if ch.isalpha()]
    if not letters:
        return False
    upper_ratio = sum(1 for ch in letters if ch.isupper()) / len(letters)
    return upper_ratio >= 0.6


_NUMBERED_LINE_PRODUCT_PATTERN = re.compile(
    r"^\s*([1-9]\d*)[\.\)]\s*(?:\*\*)?([^:\n*]{4,90}?)(?:\*\*)?(?:\s*:|\s-\s*\d|\s\(|\s*$)",
    re.MULTILINE,
)


def _extract_products_from_text(text: str, limit: int | None = None) -> list[str]:
    found: list[str] = []
    if not text:
        return found
    for _, raw_name in _NUMBERED_LINE_PRODUCT_PATTERN.findall(text):
        cleaned = " ".join(raw_name.split()).strip(" :.-")
        if len(cleaned) >= 4 and not _is_non_product_label(cleaned) and not _CUSTOMER_OWNED_LABEL_RE.search(cleaned):
            found.append(cleaned)
    for match in _BOLD_PRODUCT_PATTERN.finditer(text):
        cleaned = " ".join(match.group(1).split()).strip(" :.-")
        before = text[max(0, match.start() - 40) : match.start()]
        if _is_shop_product_bold_candidate(cleaned, before):
            found.append(cleaned)
    for match in _LIST_PRODUCT_PATTERN.findall(text):
        cleaned = " ".join(match.split()).strip(" :.-")
        if len(cleaned) >= 4 and not _is_non_product_label(cleaned) and not _CUSTOMER_OWNED_LABEL_RE.search(cleaned):
            found.append(cleaned)
    if not found:
        for sku in _SKU_PATTERN.findall(text):
            found.append(sku)
    return _dedupe_preserve_order(found, limit)


def _extract_last_sentence(text: str) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if not lines:
        return ""
    sentences: list[str] = []
    for line in lines:
        parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", line) if p.strip()]
        sentences.extend(parts or [line])
    questions = [s for s in sentences if "?" in s]
    return questions[-1] if questions else sentences[-1]


def _extract_recent_products_from_history(
    history: list[dict[str, str]],
    limit: int = 4,
) -> list[str]:
    """Extract product names/SKUs mentioned in the most recent assistant turn that listed products."""
    for item in reversed(history[-6:]):
        if item.get("role") not in ("assistant", "bot", "model"):
            continue
        found = _extract_products_from_text(item.get("text", ""))
        if found:
            return found[:limit]
    return []


def _extract_shown_products_from_history(
    history: list[dict[str, str]],
    target_category: str = "",
    limit: int = 40,
) -> list[str]:
    """Collect products already suggested across recent assistant turns (for exclusion)."""
    collected: list[str] = []
    for item in reversed(history[-30:]):
        role = item.get("role", "")
        text = item.get("text", "")
        if role not in ("assistant", "bot", "model"):
            # Stop collecting if an earlier user turn explicitly belonged to a different category
            if target_category:
                user_cats = extract_all_categories(text)
                if len(user_cats) == 1 and user_cats[0][0] != target_category:
                    if collected:
                        break
            continue

        prods = _extract_products_from_text(text)
        if not prods:
            continue

        if target_category:
            matching = [
                p for p in prods if extract_primary_category(p)[0] in ("", target_category)
            ]
            if not matching and collected:
                break
            collected.extend(matching or prods)
        else:
            collected.extend(prods)

        if len(collected) >= limit:
            break

    return _dedupe_preserve_order(collected, limit)


def _extract_recent_category_from_history(history: list[dict[str, str]]) -> tuple[str, str]:
    """Infer the active garment category (key, label) from recent conversation history."""
    for item in reversed(history[-8:]):
        role = item.get("role", "")
        text = (item.get("text") or "").strip()
        if not text:
            continue

        if role in ("assistant", "bot", "model"):
            # 1. Check products actually listed by the assistant (strongest signal)
            prods = _extract_products_from_text(text)
            if prods:
                counts: dict[str, tuple[int, str]] = {}
                for prod in prods:
                    cat_key, cat_label = extract_primary_category(prod)
                    if cat_key:
                        prev_count, _ = counts.get(cat_key, (0, cat_label))
                        counts[cat_key] = (prev_count + 1, cat_label)
                if counts:
                    top_key, (top_count, top_label) = max(
                        counts.items(), key=lambda kv: kv[1][0]
                    )
                    if top_count >= max(1, len(prods) // 2):
                        return top_key, top_label

            # 2. Check the assistant's closing question / sentence (skip multi-choice category questions)
            last_sentence = _extract_last_sentence(text)
            last_cats = extract_all_categories(last_sentence)
            if len(last_cats) == 1:
                return last_cats[0]
            if len(last_cats) >= 2:
                # Open choice question like "bạn thích set đồ, quần hay áo?" -> no committed category yet
                continue

            # 3. Fallback to whole assistant message if it references a single category
            all_cats = extract_all_categories(text)
            if len(all_cats) == 1:
                return all_cats[0]
        else:
            user_cats = extract_all_categories(text)
            if len(user_cats) == 1:
                return user_cats[0]

    return "", ""


def _extract_affirmative_offer_from_history(
    cleaned: str,
    history: list[dict[str, str]],
) -> tuple[str, str, list[str]]:
    """Handle short affirmative replies ('Có, gợi ý giúp mình') to the bot's previous offer."""
    if not _AFFIRMATIVE_REPLY_PATTERN.match(cleaned):
        return "", "", []

    last_assistant = next(
        (
            item.get("text", "")
            for item in reversed(history[-4:])
            if item.get("role") in ("assistant", "bot", "model") and item.get("text")
        ),
        "",
    )
    if not last_assistant:
        return "", "", []

    last_sentence = _extract_last_sentence(last_assistant)
    offer_cats = extract_all_categories(last_sentence)
    if len(offer_cats) != 1:
        return "", "", []

    cat_key, cat_label = offer_cats[0]
    if _PAIRING_OFFER_PATTERN.search(last_sentence):
        prev_products = _extract_recent_products_from_history(history, limit=2)
        base_context = prev_products[0] if prev_products else ""
        queries = [
            f"{cat_label} phối cùng {base_context}".strip() if base_context else f"{cat_label} phối đồ nữ",
            f"{cat_label} nữ thiết kế thanh lịch",
        ]
        return cat_key, cat_label, queries

    return cat_key, cat_label, [f"{cat_label} nữ thiết kế", f"{cat_label} mẫu mới"]


def _extract_recent_user_modifiers(
    history: list[dict[str, str]],
    active_category: str,
) -> str:
    """Pull concise context modifiers (occasion/style/color) from the last user turn on the same category."""
    for item in reversed(history[-6:]):
        if item.get("role") != "user":
            continue
        text = " ".join((item.get("text") or "").split())
        if not text:
            continue
        if _ALTERNATIVE_HINT_PATTERN.search(text) and not extract_all_categories(text):
            continue
        cats = extract_all_categories(text)
        if cats and active_category and cats[0][0] != active_category:
            is_set_substyle = (
                active_category == "set_bo"
                and cats[0][0] in ("quan_dai", "quan_short", "chan_vay")
                and not _LEAVE_SET_PATTERN.search(text)
            )
            if not is_set_substyle:
                break
        if len(text) <= 80:
            return text
    return ""


def _clean_alternative_modifier(text: str) -> str:
    stripped = _ALTERNATIVE_FILLER_PATTERN.sub(" ", text)
    stripped = re.sub(r"[^\w\sÀ-ỹà-ỹ/-]", " ", stripped)
    return " ".join(stripped.split()).strip()


def _extract_usage_labels(text: str) -> list[str]:
    labels: list[str] = []
    if not text:
        return labels
    for pattern, label in _USAGE_CONTEXT_RULES:
        if pattern.search(text) and label not in labels:
            labels.append(label)
    if not labels:
        match = _GENERIC_OCCASION_FALLBACK_PATTERN.search(text)
        if match:
            candidate = " ".join(match.group(1).split()).strip(" .,:;!?")
            if candidate and not _GENERIC_OCCASION_STOPWORDS_PATTERN.match(candidate):
                labels.append(f"dự {candidate.lower()}")
    return labels


def _extract_user_usage_context(cleaned: str, history: list[dict[str, str]]) -> str:
    """Extract usage context / occasion strictly from customer messages (current + recent history)."""
    current_labels = _extract_usage_labels(cleaned)
    if current_labels:
        return ", ".join(current_labels)

    for item in reversed(history[-8:]):
        if item.get("role") != "user":
            continue
        labels = _extract_usage_labels(item.get("text") or "")
        if labels:
            return ", ".join(labels)
    return ""


def _extract_usage_context(cleaned: str, history: list[dict[str, str]]) -> str:
    """Extract usage context / occasion from current message first, then recent history."""
    current_labels = _extract_usage_labels(cleaned)
    if current_labels:
        return ", ".join(current_labels)

    recent = history[-8:]
    for role_group in (("user",), ("assistant", "bot", "model")):
        for item in reversed(recent):
            if item.get("role") not in role_group:
                continue
            labels = _extract_usage_labels(item.get("text") or "")
            if labels:
                return ", ".join(labels)
    return ""


def _mentions_recent_product(cleaned: str, history: list[dict[str, str]]) -> bool:
    recent_products = _extract_recent_products_from_history(history, limit=5)
    if not recent_products:
        return False
    lowered = " ".join((cleaned or "").split()).casefold()
    for prod in recent_products:
        norm_prod = " ".join(prod.split()).casefold()
        if norm_prod and norm_prod in lowered:
            return True
        skus = _SKU_PATTERN.findall(prod)
        if any(sku.casefold() in lowered for sku in skus):
            return True
    return False


def _is_custom_outfit_description(cleaned: str, history: list[dict[str, str]]) -> bool:
    """Return True when the user describes their own outfit rather than referring to a store product."""
    if not cleaned:
        return False
    if _EXPLICIT_ACTIVE_PRODUCT_REF_PATTERN.search(cleaned):
        return False
    if _mentions_recent_product(cleaned, history):
        return False
    return bool(extract_primary_category(cleaned)[0])


_PERSONALIZED_ADVICE_REQUEST_RE = re.compile(
    r"(?:tư\s*vấn(?:\s+(?:giúp|cho))?"
    r"|(?:phù\s*hợp|hợp)\s+(?:với\s+)?(?:mình|em|tôi|dáng|vóc\s*dáng|tông\s*da|cơ\s*thể)"
    r"|tôn\s*dáng|vóc\s*dáng|dáng\s*người|che\s*khuyết\s*điểm|theo\s*tiêu\s*chuẩn"
    r"|nên\s*mặc\s*(?:gì|đồ\s*gì|mẫu\s*nào|váy\s*gì|áo\s*gì|quần\s*gì|set\s*gì)"
    r"|mặc\s*gì\s*(?:cho\s*)?(?:đẹp|hợp|tôn\s*dáng)"
    r"|gợi\s*ý\s+(?:giúp\s+mình|cho\s+mình|giúp\s+em|cho\s+em|trang\s*phục|đồ|bộ\s*đồ|mẫu)\b)",
    re.IGNORECASE,
)

_BODY_PROFILE_PROMPT_RE = re.compile(
    r"(?:chiều\s*cao.*cân\s*nặng|vóc\s*dáng|dáng\s*người|số\s*đo\s*3\s*vòng|tông\s*da|khuyết\s*điểm\s*muốn\s*che)",
    re.IGNORECASE | re.DOTALL,
)

_SKIP_BODY_PROFILE_RE = re.compile(
    r"^(?:gợi\s*ý\s*luôn|xem\s*mẫu\s*luôn|bỏ\s*qua|không\s*cần\s*(?:số\s*đo|thông\s*tin)|cứ\s*(?:gợi\s*ý|tư\s*vấn)\s*(?:đi|luôn|nhé)?|không\s*muốn\s*chia\s*sẻ)",
    re.IGNORECASE,
)


def _is_personalized_advice_request(cleaned: str) -> bool:
    """Return True when the customer is asking for personalized / body-appropriate fashion advice."""
    text = (cleaned or "").strip()
    if not text:
        return False
    if _EXPLICIT_ACTIVE_PRODUCT_REF_PATTERN.search(text):
        return False
    return bool(_PERSONALIZED_ADVICE_REQUEST_RE.search(text))


_OCCASION_PROMPT_RE = re.compile(
    r"(?:hoàn\s*cảnh\s*nào|dịp\s*nào|mục\s*đích.*(?:sử\s*dụng|mặc)|mặc\s*(?:đi\s*đâu|trong\s*(?:dịp|hoàn\s*cảnh)))",
    re.IGNORECASE,
)


_STYLE_REFRESH_PROMPT_RE = re.compile(
    r"(?:phong\s*cách|gu\s*(?:mặc|thời\s*trang)?|vibe)\s*(?:nào|gì|mới)",
    re.IGNORECASE,
)


def _history_asked_style_refresh(history: list[dict[str, str]]) -> bool:
    """Return True if the assistant already asked about the customer's desired new style."""
    for item in reversed(history[-10:]):
        if item.get("role") not in ("assistant", "bot", "model"):
            continue
        text = item.get("text") or ""
        if _STYLE_REFRESH_PROMPT_RE.search(text) and "?" in text:
            return True
    return False


def _history_asked_occasion(history: list[dict[str, str]]) -> bool:
    """Return True if the assistant already asked for usage occasion in this conversation."""
    for item in reversed(history[-10:]):
        if item.get("role") not in ("assistant", "bot", "model"):
            continue
        text = item.get("text") or ""
        if _OCCASION_PROMPT_RE.search(text):
            return True
    return False


def _history_asked_body_profile(history: list[dict[str, str]]) -> bool:
    """Return True if the assistant already asked for body profile info in this conversation."""
    for item in reversed(history[-10:]):
        if item.get("role") not in ("assistant", "bot", "model"):
            continue
        text = item.get("text") or ""
        if _BODY_PROFILE_PROMPT_RE.search(text) and ("?" in text or "chia sẻ" in text.casefold() or "cho selene" in text.casefold()):
            return True
    return False


def _last_assistant_asked_body_profile(history: list[dict[str, str]]) -> bool:
    """Return True if the immediately preceding assistant turn asked for body profile info."""
    last_assistant = next(
        (
            item.get("text", "")
            for item in reversed(history[-2:])
            if item.get("role") in ("assistant", "bot", "model") and item.get("text")
        ),
        "",
    )
    if not last_assistant:
        return False
    return bool(
        _BODY_PROFILE_PROMPT_RE.search(last_assistant)
        and ("?" in last_assistant or "chia sẻ" in last_assistant.casefold() or "cho selene" in last_assistant.casefold())
    )


def _is_skip_body_profile_reply(cleaned: str) -> bool:
    return bool(_SKIP_BODY_PROFILE_RE.search((cleaned or "").strip()))


def _has_body_info_in_context(context: PipelineContext, cleaned: str) -> bool:
    if context.user_preferences.has_body_profile:
        return True
    texts = [
        str(item.get("text") or "").strip()
        for item in context.history
        if item.get("role") == "user" and str(item.get("text") or "").strip()
    ]
    if cleaned:
        texts.append(cleaned)
    extracted = extract_body_info_from_texts(texts)
    return any(
        [
            extracted["height"] is not None,
            extracted["weight"] is not None,
            extracted["bust"] is not None,
            extracted["waist"] is not None,
            extracted["hip"] is not None,
            bool(extracted["body_shape"]),
            bool(extracted["skin_tone"]),
            bool(extracted["body_concerns"]),
        ]
    )


def _extract_request_before_body_prompt(history: list[dict[str, str]]) -> str:
    """Recover the customer's original request right before the bot asked for body profile info."""
    for idx in range(len(history) - 1, -1, -1):
        item = history[idx]
        if item.get("role") in ("assistant", "bot", "model") and _BODY_PROFILE_PROMPT_RE.search(item.get("text") or ""):
            for prev in range(idx - 1, -1, -1):
                if history[prev].get("role") == "user" and (history[prev].get("text") or "").strip():
                    return " ".join(history[prev]["text"].split())
    return ""


def _build_body_tailored_queries(
    base_category_label: str,
    usage_ctx: str,
    cleaned: str,
    prefs: UserPreferenceProfile,
    query_count: int,
    explicit_override_traits: dict[str, list[str]] | None = None,
) -> list[str]:
    """Build Qdrant search queries incorporating category, occasion, and body-flattering traits."""
    fit_map = {"om": "phom ôm tôn dáng", "xoe": "dáng xòe chữ A", "suong": "phom suông thanh lịch"}
    len_map = {"ngan": "dáng ngắn", "midi": "dáng midi", "dai": "dáng dài"}

    explicit_lengths = list(explicit_override_traits.get("lengths") or []) if explicit_override_traits else []
    explicit_fits = list(explicit_override_traits.get("fits") or []) if explicit_override_traits else []
    explicit_colors = list(explicit_override_traits.get("colors") or []) if explicit_override_traits else []
    trait_tokens: list[str] = []
    if explicit_fits:
        trait_tokens.append(fit_map.get(explicit_fits[0], ""))
    elif prefs.preferred_fits:
        trait_tokens.append(fit_map.get(prefs.preferred_fits[0], ""))
    if explicit_lengths:
        trait_tokens.append(len_map.get(explicit_lengths[0], ""))
    elif prefs.preferred_lengths:
        trait_tokens.append(len_map.get(prefs.preferred_lengths[0], ""))
    if explicit_colors:
        trait_tokens.append(f"màu {explicit_colors[0].lower()}")
    elif prefs.preferred_colors:
        trait_tokens.append(prefs.preferred_colors[0])
    trait_phrase = " ".join(t for t in trait_tokens if t).strip()

    queries: list[str] = []
    if base_category_label:
        if usage_ctx and trait_phrase:
            queries.append(f"{base_category_label} {usage_ctx} {trait_phrase}")
        if usage_ctx:
            queries.append(f"{base_category_label} {usage_ctx}")
        if trait_phrase:
            queries.append(f"{base_category_label} nữ {trait_phrase}")
        queries.append(f"{base_category_label} nữ thiết kế tôn dáng")
    else:
        occasion_part = f" {usage_ctx}" if usage_ctx else ""
        if trait_phrase:
            queries.append(f"đầm nữ{occasion_part} {trait_phrase}".strip())
            queries.append(f"set bộ nữ{occasion_part} {trait_phrase}".strip())
            queries.append(f"chân váy áo nữ{occasion_part} {trait_phrase}".strip())
        else:
            queries.append(f"đầm nữ thiết kế{occasion_part} tôn dáng".strip())
            queries.append(f"set bộ nữ{occasion_part} thanh lịch".strip())
            queries.append(f"áo sơ mi chân váy{occasion_part}".strip())
    if cleaned and len(queries) < query_count:
        queries.append(cleaned)
    return _dedupe_preserve_order(queries, query_count)


def _is_answering_accessory_clarification(cleaned: str, history: list[dict[str, str]]) -> bool:
    """Return True if the user is replying to the bot's accessory clarification prompt."""
    if not cleaned or not history:
        return False
    last_assistant = next(
        (
            item.get("text", "")
            for item in reversed(history[-2:])
            if item.get("role") in ("assistant", "bot", "model") and item.get("text")
        ),
        "",
    )
    if not last_assistant:
        return False
    last_sentence = _extract_last_sentence(last_assistant)
    if not _ACCESSORY_CLARIFICATION_PROMPT_PATTERN.search(last_sentence):
        return False
    if (
        _ALTERNATIVE_HINT_PATTERN.search(cleaned)
        or _COMPARE_HINT_PATTERN.search(cleaned)
        or _ACCESSORY_CLARIFICATION_NON_ANSWER_PATTERN.search(cleaned)
        or _is_chitchat_message(cleaned, has_images=False)
    ):
        return False
    return True


def _extract_customer_outfit_description(cleaned: str, history: list[dict[str, str]]) -> str:
    """Extract customer-provided outfit description from the current message or recent accessory turns."""
    if _is_custom_outfit_description(cleaned, history):
        return cleaned

    if _is_answering_accessory_clarification(cleaned, history) and _CLOTHING_DESCRIPTOR_PATTERN.search(cleaned):
        if not _ACCESSORY_CLARIFICATION_NON_ANSWER_PATTERN.search(cleaned):
            return cleaned

    for item in reversed(history[-4:]):
        if item.get("role") != "user":
            continue
        prev_text = " ".join((item.get("text") or "").split())
        if _is_custom_outfit_description(prev_text, history):
            return prev_text
    return ""


def _extract_user_measurements(
    cleaned: str,
    history: list[dict[str, str]],
) -> dict[str, Any]:
    """Extract height_cm and weight_kg from current message or recent user history."""
    height_cm: int | None = None
    weight_kg: float | None = None

    texts = [cleaned] + [
        item.get("text") or ""
        for item in reversed(history[-12:])
        if item.get("role") == "user"
    ]
    for text in texts:
        if not text:
            continue
        if height_cm is None:
            hm = _HEIGHT_CM_RE.search(text)
            if hm:
                if hm.group(1):
                    tail = hm.group(1)
                    height_cm = 100 + (int(tail) * 10 if len(tail) == 1 else int(tail))
                elif hm.group(2):
                    height_cm = int(hm.group(2))
        if weight_kg is None:
            wm = _WEIGHT_KG_RE.search(text)
            if wm:
                try:
                    weight_kg = float(wm.group(1).replace(",", "."))
                except ValueError:
                    pass
        if height_cm is not None and weight_kg is not None:
            break
    return {"height_cm": height_cm, "weight_kg": weight_kg}


def _last_assistant_is_order_confirm(history: list[dict[str, str]]) -> str:
    """Return the last assistant message text if it was an order-confirmation prompt, else ''."""
    for item in reversed(history[-2:]):
        if item.get("role") in ("assistant", "bot", "model"):
            text = (item.get("text") or "").strip()
            if text and _ORDER_CONFIRM_PROMPT_MARKER_RE.search(text):
                return text
            return ""
    return ""


def _is_order_confirm_followup(cleaned: str, history: list[dict[str, str]]) -> bool:
    """Return True if the user is replying to an active order-confirmation prompt."""
    prev_prompt = _last_assistant_is_order_confirm(history)
    if not cleaned or not prev_prompt:
        return False
    if (
        _ORDER_CONFIRM_YES_RE.match(cleaned)
        or _ORDER_REMOVE_ITEM_RE.search(cleaned)
        or _ORDER_KEEP_ONLY_RE.search(cleaned)
        or _ORDER_ADD_ITEM_RE.search(cleaned)
        or _HAS_MEASUREMENT_VALUE_PATTERN.search(cleaned)
    ):
        return True
    if _ORDER_REMOVE_PROMPT_MARKER_RE.search(prev_prompt):
        prev_products = _extract_products_from_text(prev_prompt)
        if _match_products_by_ref(cleaned, prev_products):
            return True
    return False


def _match_products_by_ref(cleaned: str, products: list[str]) -> list[str]:
    """Match one or more products from `products` referenced by ordinal, name, SKU, or category."""
    if not cleaned or not products:
        return []
    matched: list[str] = []
    for idx in _extract_ordinal_indices(cleaned, len(products)):
        matched.append(products[idx])

    if not matched and not _HAS_MEASUREMENT_VALUE_PATTERN.search(cleaned):
        for num_match in re.finditer(
            r"(?<!\w)(?:số\s*)?([1-9]\d*)(?!\w|\s*(?:kg|cm|m\d|k\b|tr|triệu|đ|vnđ))",
            cleaned,
            re.IGNORECASE,
        ):
            idx = int(num_match.group(1)) - 1
            if 0 <= idx < len(products):
                matched.append(products[idx])

    cleaned_cf = cleaned.casefold()
    for prod in products:
        if prod.casefold() in cleaned_cf:
            matched.append(prod)
            continue
        skus = _SKU_PATTERN.findall(prod)
        if any(sku.casefold() in cleaned_cf for sku in skus):
            matched.append(prod)

    if not matched:
        ref_cat = extract_primary_category(cleaned)[0]
        if not ref_cat and re.search(r"(?<!\w)(?:set|bộ)(?!\w)", cleaned, re.IGNORECASE):
            ref_cat = "set_bo"
        if ref_cat:
            matched.extend(p for p in products if extract_primary_category(p)[0] == ref_cat)

    return _dedupe_preserve_order(matched, len(products))


def _resolve_order_confirm_edit(
    cleaned: str,
    history: list[dict[str, str]],
    current_products: list[str],
    prev_prompt: str = "",
) -> tuple[str, list[str]]:
    """Resolve user response to an order_confirm prompt.

    Returns (action, updated_products) where action is one of:
    - 'confirm': user confirmed the order -> proceed to staff handoff
    - 'update': updated/unchanged product list -> stay in order_confirm
    - 'ask_remove': user wants to remove an item but didn't specify which
    - 'ask_add': user wants to add another product but didn't specify what kind/item
    - 'browse_add': user specified what new product they want to search/browse to add
    """
    if _ORDER_CONFIRM_YES_RE.match(cleaned):
        return "confirm", current_products

    if _ORDER_KEEP_ONLY_RE.search(cleaned):
        kept = _match_products_by_ref(cleaned, current_products)
        if kept:
            return "update", kept
        return "ask_remove", current_products

    if _ORDER_REMOVE_ITEM_RE.search(cleaned):
        to_remove = _match_products_by_ref(cleaned, current_products)
        if to_remove:
            remove_cf = {p.casefold() for p in to_remove}
            remaining = [p for p in current_products if p.casefold() not in remove_cf]
            return "update", remaining
        return "ask_remove", current_products

    if _ORDER_ADD_ITEM_RE.search(cleaned):
        all_known: list[str] = []
        for item in history:
            if item.get("role") in ("assistant", "bot", "model"):
                all_known = _dedupe_preserve_order(
                    [*all_known, *_extract_products_from_text(item.get("text") or "")]
                )
        current_cf = {p.casefold() for p in current_products}
        candidates = [p for p in all_known if p.casefold() not in current_cf]
        # Only auto-add from history if user explicitly referenced an item by name or SKU
        cleaned_cf = cleaned.casefold()
        explicit_to_add = [
            prod
            for prod in candidates
            if prod.casefold() in cleaned_cf
            or any(sku.casefold() in cleaned_cf for sku in _SKU_PATTERN.findall(prod))
        ]
        if explicit_to_add:
            return "update", _dedupe_preserve_order([*current_products, *explicit_to_add])
        if not extract_primary_category(cleaned)[0] and not _SKU_PATTERN.search(cleaned):
            return "ask_add", current_products
        return "browse_add", current_products

    if prev_prompt and _ORDER_REMOVE_PROMPT_MARKER_RE.search(prev_prompt):
        to_remove = _match_products_by_ref(cleaned, current_products)
        if to_remove:
            remove_cf = {p.casefold() for p in to_remove}
            remaining = [p for p in current_products if p.casefold() not in remove_cf]
            return "update", remaining
        if not _HAS_MEASUREMENT_VALUE_PATTERN.search(cleaned) and not extract_primary_category(cleaned)[0]:
            return "ask_remove", current_products

    if _HAS_MEASUREMENT_VALUE_PATTERN.search(cleaned):
        return "update", current_products

    return "browse_add", current_products


def _extract_explicit_products_in_message(
    text: str,
    last_assistant_products: list[str],
    known_products: list[str],
) -> list[str]:
    """Extract products explicitly referenced by [Về sản phẩm: ...], ordinal, exact name, or SKU."""
    matched: list[str] = []
    if not text:
        return matched

    prefix_match = _REPLY_PRODUCT_PREFIX_PATTERN.search(text)
    if prefix_match:
        target = " ".join(prefix_match.group(1).split()).strip()
        if target and not _is_non_product_label(target):
            matched.append(target)

    if last_assistant_products:
        for idx in _extract_ordinal_indices(text, len(last_assistant_products)):
            matched.append(last_assistant_products[idx])

    text_cf = text.casefold()
    for prod in known_products:
        prod_cf = prod.casefold()
        if prod_cf in text_cf:
            matched.append(prod)
            continue
        skus = _SKU_PATTERN.findall(prod)
        if any(sku.casefold() in text_cf for sku in skus):
            matched.append(prod)

    return _dedupe_preserve_order(matched)


def _collect_interested_products_from_history(
    cleaned: str,
    history: list[dict[str, str]],
    limit: int | None = None,
) -> list[str]:
    """Scan full conversation history to collect ONLY products the customer explicitly showed interest in."""
    all_known_products: list[str] = []
    for item in history:
        if item.get("role") in ("assistant", "bot", "model"):
            prods = _extract_products_from_text(item.get("text") or "")
            if prods:
                all_known_products = _dedupe_preserve_order([*all_known_products, *prods])

    interested: list[str] = []
    known_products: list[str] = []
    last_assistant_products: list[str] = []

    for item in history:
        role = item.get("role", "")
        text = " ".join((item.get("text") or "").split())
        if not text:
            continue
        if role in ("assistant", "bot", "model"):
            prods = _extract_products_from_text(text)
            if prods:
                last_assistant_products = prods
                known_products = _dedupe_preserve_order([*known_products, *prods])
                if _ORDER_CONFIRM_PROMPT_MARKER_RE.search(text):
                    # Sync with the reconciled order_confirm list (respects prior user removals/edits)
                    interested = list(prods)
        else:
            explicit = _extract_explicit_products_in_message(
                text, last_assistant_products, all_known_products
            )
            if _NEGATIVE_INTEREST_PATTERN.search(text):
                to_remove = list(explicit)
                if not to_remove and len(last_assistant_products) == 1:
                    to_remove = [last_assistant_products[0]]
                if to_remove:
                    remove_cf = {p.casefold() for p in to_remove}
                    interested = [p for p in interested if p.casefold() not in remove_cf]
                continue

            if explicit:
                interested.extend(explicit)
            elif last_assistant_products:
                if _POSITIVE_INTEREST_PATTERN.search(text):
                    if len(last_assistant_products) == 1:
                        interested.append(last_assistant_products[0])
                    else:
                        user_cat = extract_primary_category(text)[0]
                        if user_cat:
                            matched_prods = [
                                p
                                for p in last_assistant_products
                                if extract_primary_category(p)[0] == user_cat
                            ]
                            if len(matched_prods) == 1:
                                interested.append(matched_prods[0])
                elif len(last_assistant_products) == 1 and _SINGLE_PRODUCT_INTEREST_FOLLOWUP_RE.search(text):
                    msg_cat = extract_primary_category(text)[0]
                    prod_cat = extract_primary_category(last_assistant_products[0])[0]
                    if not msg_cat or not prod_cat or msg_cat == prod_cat:
                        interested.append(last_assistant_products[0])

    # Also check products explicitly referenced in the current order message
    if cleaned:
        current_explicit = _extract_explicit_products_in_message(
            cleaned, last_assistant_products, all_known_products
        )
        if _ORDER_KEEP_ONLY_RE.search(cleaned) and current_explicit:
            return _dedupe_preserve_order(current_explicit, limit)

        interested.extend(current_explicit)

        if _EXPLICIT_ALL_SHOWN_ORDER_RE.search(cleaned) and last_assistant_products:
            interested.extend(last_assistant_products)

        for ref_match in _RETROSPECTIVE_CATEGORY_REF_RE.finditer(cleaned):
            ref_token = ref_match.group(1)
            ref_cat = "set_bo" if ref_token.casefold() in ("set", "bộ") else extract_primary_category(ref_token)[0]
            if ref_cat:
                already_has_cat = any(
                    extract_primary_category(p)[0] == ref_cat for p in interested
                )
                if not already_has_cat:
                    matching_known = [
                        p for p in reversed(known_products) if extract_primary_category(p)[0] == ref_cat
                    ]
                    if len(matching_known) == 1:
                        interested.append(matching_known[0])

        if not current_explicit and last_assistant_products:
            for deictic_match in _DEICTIC_THIS_PRODUCT_RE.finditer(cleaned):
                if len(last_assistant_products) == 1:
                    interested.append(last_assistant_products[0])
                else:
                    token = deictic_match.group(1)
                    deictic_cat = (
                        "set_bo"
                        if token.casefold() in ("set", "bộ", "set bộ", "set đồ")
                        else extract_primary_category(token)[0]
                    )
                    if deictic_cat:
                        matched_prods = [
                            p
                            for p in last_assistant_products
                            if extract_primary_category(p)[0] == deictic_cat
                        ]
                        if len(matched_prods) == 1:
                            interested.append(matched_prods[0])

    return _dedupe_preserve_order(interested, limit)


def _split_reply_product_prefix(cleaned: str) -> tuple[str, str]:
    """Split '[Về sản phẩm: NAME] user message' into (product_name, user_body)."""
    if not cleaned:
        return "", ""
    prefix_match = _REPLY_PRODUCT_PREFIX_PATTERN.search(cleaned)
    if not prefix_match:
        return "", cleaned
    product_name = " ".join(prefix_match.group(1).split()).strip()
    body = " ".join(cleaned[prefix_match.end() :].split()).strip()
    return product_name, body


def _resolve_reference_product_name(
    cleaned: str,
    history: list[dict[str, str]],
    *,
    reply_product_name: str = "",
) -> str:
    """Resolve the specific shop product the user wants similar/equivalent alternatives for."""
    if reply_product_name:
        return reply_product_name

    recent_products = _extract_recent_products_from_history(history, limit=5)
    known_products = _extract_shown_products_from_history(history, limit=15)
    explicit = _extract_explicit_products_in_message(cleaned, recent_products, known_products)
    if explicit:
        return explicit[0]

    # If the user refers to a single product just discussed ("bộ như này", "mẫu tương đương")
    if len(recent_products) == 1:
        return recent_products[0]

    for item in reversed(history[-6:]):
        if item.get("role") != "user":
            continue
        hist_match = _REPLY_PRODUCT_PREFIX_PATTERN.search(item.get("text") or "")
        if hist_match:
            target = " ".join(hist_match.group(1).split()).strip()
            if target:
                return target
    return ""


def _resolve_followup_products(
    cleaned: str,
    history: list[dict[str, str]],
) -> list[str]:
    """Identify the specific product(s) a follow-up turn refers to."""
    prefix_match = _REPLY_PRODUCT_PREFIX_PATTERN.search(cleaned)
    if prefix_match:
        target = " ".join(prefix_match.group(1).split()).strip()
        if target:
            return [target]

    recent_products = _extract_recent_products_from_history(history, limit=5)
    if not recent_products:
        for item in reversed(history[-6:]):
            if item.get("role") != "user":
                continue
            hist_match = _REPLY_PRODUCT_PREFIX_PATTERN.search(item.get("text") or "")
            if hist_match:
                target = " ".join(hist_match.group(1).split()).strip()
                if target:
                    return [target]
        return []

    known_products = _extract_shown_products_from_history(history, limit=15)
    explicit = _extract_explicit_products_in_message(cleaned, recent_products, known_products)
    if explicit:
        return explicit[:4]

    return recent_products[:4]


def _resolve_compare_products(
    cleaned: str,
    history: list[dict[str, str]],
) -> list[str]:
    """Identify the 2+ shop products from history that the customer is comparing or hesitating between."""
    recent_products = _extract_recent_products_from_history(history, limit=5)
    known_products = _extract_shown_products_from_history(history, limit=15)
    explicit = _extract_explicit_products_in_message(cleaned, recent_products, known_products)
    if len(explicit) >= 2:
        return explicit[:4]
    if len(recent_products) >= 2:
        if len(explicit) == 1:
            other = next((p for p in recent_products if p.casefold() != explicit[0].casefold()), None)
            return [explicit[0], other] if other else recent_products[:2]
        return recent_products[:2]
    if len(known_products) >= 2:
        return known_products[:2]
    return explicit


def _parse_rewrite_output(
    raw: str,
    fallback_query: str,
    max_queries: int,
) -> tuple[str, bool, list[str], list[str], list[str]]:
    """Parse structured JSON {intent, is_vague, active_products, queries, must_have_constraints} or legacy query list."""
    text = raw.strip()
    if not text:
        return "new_search", False, [], [fallback_query], []

    cleaned_json = re.sub(
        r"^```(?:json)?\s*|\s*```$",
        "",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    ).strip()

    obj_match = re.search(r"\{.*\}", cleaned_json, flags=re.DOTALL)
    if obj_match:
        try:
            parsed = json.loads(obj_match.group(0))
            if isinstance(parsed, dict):
                raw_intent = str(parsed.get("intent") or "").strip().lower()
                intent = raw_intent if raw_intent in _VALID_INTENTS else "new_search"
                is_vague = bool(parsed.get("is_vague", False))
                raw_active = parsed.get("active_products")
                active_limit = None if intent == "order_handoff" else 4
                active_products = (
                    _dedupe_preserve_order(
                        [
                            str(x)
                            for x in raw_active
                            if str(x).strip() and not _is_non_product_label(str(x))
                        ],
                        active_limit,
                    )
                    if isinstance(raw_active, list)
                    else []
                )
                raw_queries = parsed.get("queries")
                queries = (
                    _dedupe_preserve_order([str(x) for x in raw_queries if str(x).strip()], max_queries)
                    if isinstance(raw_queries, list)
                    else []
                )
                raw_constraints = parsed.get("must_have_constraints")
                must_have_constraints = (
                    _dedupe_preserve_order(
                        [str(x).strip() for x in raw_constraints if str(x).strip()],
                        5,
                    )
                    if isinstance(raw_constraints, list)
                    and intent not in ("chitchat", "order_handoff", "clarify")
                    else []
                )
                return intent, (False if intent == "clarify" else is_vague), active_products, (
                    []
                    if intent in ("chitchat", "order_handoff", "clarify")
                    else (
                        []
                        if intent == "compare" and not active_products
                        else (queries or active_products or [fallback_query])
                    )
                ), must_have_constraints
        except json.JSONDecodeError:
            pass

    candidates: list[str] = []
    arr_match = re.search(r"\[.*\]", cleaned_json, flags=re.DOTALL)
    if arr_match:
        try:
            parsed = json.loads(arr_match.group(0))
            if isinstance(parsed, list):
                candidates = [str(item).strip() for item in parsed if str(item).strip()]
        except json.JSONDecodeError:
            candidates = []

    if not candidates:
        for line in text.splitlines():
            item = re.sub(r"^\s*(?:\d+[\.\)]\s*|[-*•]\s*)", "", line).strip().strip('"\',')
            if item:
                candidates.append(item)

    queries = _dedupe_preserve_order(candidates, max_queries) or [fallback_query]
    return "new_search", False, [], queries, []


class RewriteWorker(BaseWorker):
    """Analyzes conversation context and rewrites the user question into Qdrant queries."""

    def __init__(self, llm_client: LLMClient) -> None:
        self.llm_client = llm_client

    async def run(self, context: PipelineContext) -> PipelineContext:
        from app.services.styling_planner import try_plan
        if await try_plan(context, self.llm_client):
            return context
        cleaned = " ".join(context.original_message.split())
        reply_product_name, user_text_body = _split_reply_product_prefix(cleaned)
        trait_source_text = user_text_body if reply_product_name else cleaned
        context.explicit_override_traits = _extract_explicit_traits(trait_source_text)
        context.clarify_topic = ""
        context.price_filter = _extract_price_filter(trait_source_text)
        context.handoff_to_staff = False
        context.handoff_reason = None
        context.active_substyle = ""
        context.reference_product_name = ""
        context.reference_product_profile = {}
        context.color_constraint_unmatched = False
        if not cleaned:
            context.rewritten_query = ""
            context.rewritten_queries = []
            context.conversation_intent = "new_search"
            context.active_category = ""
            context.active_category_label = ""
            context.active_product_names = []
            context.excluded_product_names = []
            context.category_exhausted = False
            context.is_vague_query = False
            context.is_accessory_request = False
            context.accessory_outfit_description = ""
            context.accessory_usage_context = ""
            return context

        query_count = max(1, min(settings.rewrite_query_count, 5))
        is_order_handoff = _is_order_handoff_message(cleaned, context.history)
        order_confirm_prev = _last_assistant_is_order_confirm(context.history)
        msg_cat_key, msg_cat_label = extract_requested_category(cleaned)
        heuristic_vague = _is_vague_category_query(
            cleaned, msg_cat_key, has_images=bool(context.images)
        )
        history_cat_key, history_cat_label = _extract_recent_category_from_history(context.history)
        is_set_refinement = _is_set_component_refinement(cleaned, history_cat_key, msg_cat_key)
        if is_set_refinement:
            msg_cat_key = "set_bo"
            msg_cat_label = "Set bộ"
        is_similar_product_hint = (not context.images) and bool(
            _SIMILAR_PRODUCT_HINT_PATTERN.search(trait_source_text)
        )
        is_alternative_hint = (
            bool(_ALTERNATIVE_HINT_PATTERN.search(trait_source_text))
            or is_similar_product_hint
            or is_set_refinement
        )
        reference_product_name = (
            _resolve_reference_product_name(
                cleaned,
                context.history,
                reply_product_name=reply_product_name,
            )
            if (is_alternative_hint and not context.images)
            else ""
        )
        has_reference_product = bool(reference_product_name or context.anchor_product_id)
        is_compare_hint = bool(_COMPARE_HINT_PATTERN.search(cleaned))
        clarify_topic = _detect_clarify_or_info_request(cleaned, has_images=bool(context.images))
        is_accessory_clarification_reply = _is_answering_accessory_clarification(cleaned, context.history)
        is_accessory_hint = bool(_ACCESSORY_HINT_PATTERN.search(cleaned)) or is_accessory_clarification_reply
        context.is_accessory_request = is_accessory_hint
        is_custom_outfit = (
            _is_custom_outfit_description(cleaned, context.history)
            if is_accessory_hint
            else False
        )
        if is_accessory_hint:
            context.accessory_outfit_description = _extract_customer_outfit_description(
                cleaned, context.history
            )
            context.accessory_usage_context = _extract_usage_context(cleaned, context.history)
        else:
            context.accessory_outfit_description = ""
            context.accessory_usage_context = ""

        recent_products_for_ref = _extract_recent_products_from_history(context.history, limit=5)
        has_ordinal_ref = bool(
            recent_products_for_ref
            and _extract_ordinal_indices(cleaned, len(recent_products_for_ref))
        )
        is_suitability_followup = bool(
            recent_products_for_ref and _SUITABILITY_FOLLOWUP_PATTERN.search(cleaned)
        )
        is_followup_hint = (
            bool(
                _FOLLOWUP_HINT_PATTERN.search(cleaned)
                or is_suitability_followup
                or has_ordinal_ref
                or is_accessory_hint
                or is_order_handoff
            )
            and not is_alternative_hint
        )
        fallback_active = (
            _collect_interested_products_from_history(cleaned, context.history)
            if is_order_handoff
            else (
                _resolve_followup_products(cleaned, context.history)
                if is_followup_hint and not is_custom_outfit
                else []
            )
        )
        if (
            not clarify_topic
            and not fallback_active
            and not is_alternative_hint
            and not is_order_handoff
            and not context.price_filter
            and not _SKU_PATTERN.search(cleaned)
            and not _EXPLICIT_ACTIVE_PRODUCT_REF_PATTERN.search(cleaned)
            and not context.images
            and _detect_category_choice(cleaned)
        ):
            clarify_topic = "category_choice"
        elif (
            not clarify_topic
            and not fallback_active
            and not is_alternative_hint
            and not is_order_handoff
            and not context.price_filter
            and not _SKU_PATTERN.search(cleaned)
            and not _EXPLICIT_ACTIVE_PRODUCT_REF_PATTERN.search(cleaned)
            and not context.images
            and not msg_cat_key
            and _STYLE_CHANGE_REQUEST_RE.search(cleaned)
            and not _EXPLICIT_TARGET_STYLE_RE.search(cleaned)
            and not _history_asked_style_refresh(context.history)
        ):
            clarify_topic = "style_refresh"

        # 0a. Xử lý phản hồi ngay sau bước xác nhận đơn (xác nhận chốt / gửi số đo / bỏ bớt / thêm sản phẩm)
        if order_confirm_prev and not context.images:
            current_order_products = _extract_products_from_text(order_confirm_prev)
            if not current_order_products:
                current_order_products = _collect_interested_products_from_history(cleaned, context.history)
            action, updated_products = _resolve_order_confirm_edit(
                cleaned, context.history, current_order_products, prev_prompt=order_confirm_prev
            )
            if action == "confirm":
                context.handoff_to_staff = True
                context.handoff_reason = "order_intent"
                context.conversation_intent = "order_handoff"
                context.active_product_names = updated_products
                context.excluded_product_names = []
                context.is_vague_query = False
                context.rewritten_queries = []
                context.rewritten_query = ""
                return context
            if action in ("update", "ask_remove", "ask_add"):
                context.handoff_to_staff = False
                context.handoff_reason = None
                context.conversation_intent = "order_confirm"
                if action == "ask_remove":
                    context.clarify_topic = "order_remove"
                elif action == "ask_add":
                    context.clarify_topic = "order_add"
                else:
                    context.clarify_topic = ""
                context.active_product_names = updated_products
                context.excluded_product_names = []
                context.is_vague_query = False
                context.rewritten_queries = []
                context.rewritten_query = ""
                return context

        # Bỏ bước gọi LLM viết lại câu hỏi với tin nhắn chỉ có chữ (tiết kiệm 1 lượt gọi LLM).
        # Vẫn dùng LLM khi có ảnh vì cần hiểu ảnh để tạo truy vấn tìm kiếm.
        use_llm_rewrite = self.llm_client.is_configured() and (
            settings.rewrite_llm_enabled or bool(context.images)
        )
        if not use_llm_rewrite:
            context.category_exhausted = False

            # 0. Khách có ý định chốt đơn / lên đơn -> nếu đã có sản phẩm trong lịch sử thì rà soát, tư vấn size & xin xác nhận trước khi chuyển nhân viên
            if is_order_handoff:
                resolved_key = (
                    msg_cat_key
                    or (extract_primary_category(fallback_active[0])[0] if fallback_active else "")
                    or history_cat_key
                )
                resolved_label = (
                    msg_cat_label
                    or (extract_primary_category(fallback_active[0])[1] if fallback_active else "")
                    or history_cat_label
                )
                if fallback_active:
                    context.handoff_to_staff = False
                    context.handoff_reason = None
                    context.conversation_intent = "order_confirm"
                    context.active_category = resolved_key
                    context.active_category_label = resolved_label
                    context.active_product_names = fallback_active
                    context.excluded_product_names = []
                    context.is_vague_query = False
                    context.rewritten_queries = []
                    context.rewritten_query = ""
                    return context
                context.handoff_to_staff = True
                context.handoff_reason = "order_intent"
                context.conversation_intent = "order_handoff"
                context.active_category = resolved_key
                context.active_category_label = resolved_label
                context.active_product_names = []
                context.excluded_product_names = []
                context.is_vague_query = False
                context.rewritten_queries = []
                context.rewritten_query = ""
                return context

            # 1. Reply đồng ý theo đề xuất của bot ở lượt trước (vd: "Có, gợi ý giúp mình" sau khi bot hỏi gợi ý áo phối cùng)
            if not msg_cat_key and context.history:
                offer_key, offer_label, offer_queries = _extract_affirmative_offer_from_history(
                    cleaned, context.history
                )
                if offer_key and offer_queries:
                    context.conversation_intent = "new_search"
                    context.active_category = offer_key
                    context.active_category_label = offer_label
                    context.active_product_names = []
                    context.excluded_product_names = []
                    context.is_vague_query = False
                    context.rewritten_queries = _dedupe_preserve_order(offer_queries, query_count)
                    context.rewritten_query = context.rewritten_queries[0]
                    return context

            # 1b. Tin nhắn chào hỏi, cảm ơn, từ chối hoặc trò chuyện bình thường không mang tính tư vấn
            if _is_chitchat_message(cleaned, has_images=bool(context.images)) and not _last_assistant_asked_body_profile(context.history):
                context.conversation_intent = "chitchat"
                context.active_category = ""
                context.active_category_label = ""
                context.active_product_names = []
                context.excluded_product_names = []
                context.category_exhausted = False
                context.is_vague_query = False
                context.rewritten_queries = []
                context.rewritten_query = ""
                return context

            # 1b-2. Xử lý ngay lượt khách phản hồi sau khi bot hỏi thông tin vóc dáng / tiêu chuẩn cá nhân
            if not clarify_topic and _last_assistant_asked_body_profile(context.history) and not context.images:
                prev_req = _extract_request_before_body_prompt(context.history)
                prev_cat_key, prev_cat_label = extract_requested_category(prev_req) if prev_req else ("", "")
                resolved_key = msg_cat_key or prev_cat_key or history_cat_key
                resolved_label = msg_cat_label or prev_cat_label or history_cat_label
                user_usage_ctx = _extract_user_usage_context(
                    f"{cleaned} {prev_req}".strip(), context.history
                )
                if _is_skip_body_profile_reply(cleaned) or _has_body_info_in_context(context, cleaned):
                    if not user_usage_ctx and not _history_asked_occasion(context.history):
                        context.conversation_intent = "clarify"
                        context.clarify_topic = "occasion"
                        context.active_category = resolved_key
                        context.active_category_label = resolved_label
                        context.active_product_names = []
                        context.excluded_product_names = []
                        context.is_vague_query = False
                        context.rewritten_queries = []
                        context.rewritten_query = ""
                        return context
                    context.conversation_intent = "new_search"
                    context.active_category = resolved_key
                    context.active_category_label = resolved_label
                    context.active_product_names = []
                    context.excluded_product_names = []
                    context.is_vague_query = False
                    context.rewritten_queries = _build_body_tailored_queries(
                        resolved_label,
                        user_usage_ctx,
                        cleaned if not _is_skip_body_profile_reply(cleaned) else prev_req,
                        context.user_preferences,
                        query_count,
                        context.explicit_override_traits,
                    )
                    context.rewritten_query = context.rewritten_queries[0]
                    return context

            # 1c. Yêu cầu lọc chưa có giá trị ("Lọc theo tầm giá"), bước chuẩn bị gửi số đo, hỏi bảng size / chính sách / kiến thức chung
            if clarify_topic:
                context.conversation_intent = "clarify"
                context.clarify_topic = clarify_topic
                context.active_category = msg_cat_key or history_cat_key
                context.active_category_label = msg_cat_label or history_cat_label
                context.active_product_names = fallback_active if clarify_topic == "measurement" else []
                context.excluded_product_names = []
                context.is_vague_query = False
                context.rewritten_queries = []
                context.rewritten_query = ""
                return context

            # 1d. Trường hợp 1 (Cá nhân hóa): khách nhờ tư vấn trang phục -> hỏi rõ mục đích sử dụng và số đo/vóc dáng trước khi tư vấn
            has_body_info = _has_body_info_in_context(context, cleaned)
            pre_usage_ctx = _extract_user_usage_context(cleaned, context.history)
            if (
                not context.images
                and not fallback_active
                and not is_alternative_hint
                and not is_compare_hint
                and not is_accessory_hint
                and _is_personalized_advice_request(cleaned)
            ):
                if not pre_usage_ctx and not _history_asked_occasion(context.history):
                    context.conversation_intent = "clarify"
                    context.clarify_topic = "occasion"
                    context.active_category = msg_cat_key or history_cat_key
                    context.active_category_label = msg_cat_label or history_cat_label
                    context.active_product_names = []
                    context.excluded_product_names = []
                    context.is_vague_query = False
                    context.rewritten_queries = []
                    context.rewritten_query = ""
                    return context
                if not has_body_info and not _history_asked_body_profile(context.history):
                    context.conversation_intent = "clarify"
                    context.clarify_topic = "body_profile"
                    context.active_category = msg_cat_key or history_cat_key
                    context.active_category_label = msg_cat_label or history_cat_label
                    context.active_product_names = []
                    context.excluded_product_names = []
                    context.is_vague_query = False
                    context.rewritten_queries = []
                    context.rewritten_query = ""
                    return context

            # 2. Khách muốn xem mẫu khác / thay thế / mẫu tương đương / chê mẫu vừa gợi ý
            if is_alternative_hint and (
                not msg_cat_key
                or msg_cat_key == history_cat_key
                or has_reference_product
            ):
                ref_cat_key, ref_cat_label = (
                    extract_primary_category(reference_product_name)
                    if reference_product_name
                    else ("", "")
                )
                body_cat_key, body_cat_label = (
                    extract_requested_category(user_text_body)
                    if reply_product_name
                    else (msg_cat_key, msg_cat_label)
                )
                if (
                    ref_cat_key == "set_bo"
                    and body_cat_key in ("quan_dai", "quan_short", "chan_vay")
                    and not _LEAVE_SET_PATTERN.search(user_text_body)
                ):
                    body_cat_key, body_cat_label = "set_bo", "Set bộ"
                resolved_key = body_cat_key or ref_cat_key or msg_cat_key or history_cat_key
                resolved_label = body_cat_label or ref_cat_label or msg_cat_label or history_cat_label
                shown_products = _extract_shown_products_from_history(
                    context.history,
                    target_category=resolved_key,
                    limit=40,
                )
                excluded_list = _dedupe_preserve_order(
                    [
                        *([reference_product_name] if reference_product_name else []),
                        *shown_products,
                    ],
                    40,
                )
                context.conversation_intent = "alternative"
                context.active_category = resolved_key
                context.active_category_label = resolved_label
                context.active_product_names = []
                context.reference_product_name = reference_product_name
                context.excluded_product_names = excluded_list
                context.is_vague_query = not bool(resolved_key or has_reference_product)

                alt_colors, usage_labels = _resolve_alternative_context(
                    context, trait_source_text, resolved_key
                )
                color_phrase = " ".join(f"màu {c.lower()}" for c in alt_colors)
                usage_phrase = usage_labels[0] if usage_labels else ""
                constraint_phrase = " ".join(part for part in (color_phrase, usage_phrase) if part).strip()

                alt_queries: list[str] = []
                modifier = _clean_alternative_modifier(trait_source_text)
                if resolved_label:
                    if modifier:
                        alt_queries.append(f"{resolved_label} {modifier} {constraint_phrase}".strip())
                    if resolved_key == "set_bo" and re.search(
                        r"quần\s*(?:dài|ống\s*rộng|ống\s*suông|suông|tây|âu)",
                        trait_source_text,
                        re.IGNORECASE,
                    ):
                        alt_queries.append("Set bộ thiết kế áo và quần dài ống suông")
                    elif resolved_key == "set_bo" and re.search(
                        r"quần\s*(?:short|sooc|đùi|ngắn)",
                        trait_source_text,
                        re.IGNORECASE,
                    ):
                        alt_queries.append("Set bộ thiết kế áo và quần short ngắn")
                    elif resolved_key == "set_bo" and re.search(
                        r"chân\s*váy",
                        trait_source_text,
                        re.IGNORECASE,
                    ):
                        alt_queries.append("Set bộ thiết kế áo và chân váy midi")
                    if constraint_phrase:
                        alt_queries.append(f"{resolved_label} {constraint_phrase}".strip())
                        alt_queries.append(f"{resolved_label} {constraint_phrase} thiết kế thanh lịch".strip())
                    prev_user_ctx = _extract_recent_user_modifiers(context.history, resolved_key)
                    if prev_user_ctx:
                        unavailable_colors = _extract_assistant_unavailable_colors(context.history)
                        prev_colors = set(_extract_colors_from_text(prev_user_ctx))
                        if not (unavailable_colors and prev_colors & unavailable_colors and alt_colors):
                            if resolved_label.casefold() in prev_user_ctx.casefold():
                                alt_queries.append(prev_user_ctx)
                            else:
                                alt_queries.append(f"{resolved_label} {prev_user_ctx}")
                    alt_queries.append(f"{resolved_label} nữ thiết kế")
                    alt_queries.append(f"{resolved_label} mẫu mới thanh lịch trẻ trung")
                else:
                    if constraint_phrase:
                        alt_queries.append(f"{trait_source_text} {constraint_phrase}".strip())
                    alt_queries.append(trait_source_text or cleaned)

                context.rewritten_queries = _dedupe_preserve_order(alt_queries, query_count)
                context.rewritten_query = context.rewritten_queries[0]
                _apply_substyle_state(context, trait_source_text, query_count)
                return context

            # 2b. Khách phân vân / lưỡng lự / nhờ so sánh giữa 2+ sản phẩm
            if is_compare_hint:
                compare_products = (
                    _resolve_compare_products(cleaned, context.history)
                    if not context.images
                    else []
                )
                context.conversation_intent = "compare"
                context.active_category = msg_cat_key or history_cat_key
                context.active_category_label = msg_cat_label or history_cat_label
                context.active_product_names = compare_products
                context.excluded_product_names = []
                context.is_vague_query = False
                context.rewritten_queries = (
                    _dedupe_preserve_order(compare_products, query_count)
                    if compare_products
                    else []
                )
                context.rewritten_query = (
                    context.rewritten_queries[0] if context.rewritten_queries else ""
                )
                return context

            # 3. Hỏi tiếp về sản phẩm đang tư vấn (size, cân nặng, mẫu số 2, [Về sản phẩm: ...])
            if fallback_active:
                prod_cat_key, prod_cat_label = extract_primary_category(fallback_active[0])
                resolved_key = prod_cat_key or msg_cat_key or history_cat_key
                resolved_label = prod_cat_label or msg_cat_label or history_cat_label
                context.conversation_intent = "followup"
                context.active_category = resolved_key
                context.active_category_label = resolved_label
                context.active_product_names = fallback_active
                context.excluded_product_names = []
                context.is_vague_query = False
                if is_suitability_followup and resolved_label:
                    fallback_queries = [*fallback_active, f"{resolved_label} che khuyết điểm tôn dáng"]
                else:
                    fallback_queries = [*fallback_active, cleaned]
                context.rewritten_queries = _dedupe_preserve_order(fallback_queries, query_count)
                context.rewritten_query = context.rewritten_queries[0]
                _apply_substyle_state(context, cleaned, query_count)
                return context

            # 3b. Hỏi gợi ý phụ kiện với trang phục khách tự mô tả (hoặc chưa có sản phẩm cụ thể của shop)
            if is_accessory_hint:
                context.conversation_intent = "followup"
                context.active_category = msg_cat_key or history_cat_key
                context.active_category_label = msg_cat_label or history_cat_label
                context.active_product_names = []
                context.excluded_product_names = []
                context.is_vague_query = False
                context.rewritten_queries = []
                context.rewritten_query = ""
                return context

            # 4. Câu trả lời ngắn bổ sung tiêu chí cho loại đồ đang hỏi ở lượt trước (vd: "Đi làm / Công sở", "Tông tối", "Dáng dài", "500k - 1 triệu", "Chất liệu mát mẻ")
            if (
                not msg_cat_key
                and history_cat_key
                and not heuristic_vague
                and not _GREETING_OR_CLOSING_PATTERN.match(cleaned)
                and (len(cleaned) <= 120 or bool(_CLOTHING_DESCRIPTOR_PATTERN.search(cleaned)))
            ):
                step4_usage_ctx = _extract_user_usage_context(cleaned, context.history)
                already_shown_any = bool(_extract_shown_products_from_history(context.history, limit=1))
                if (
                    not context.images
                    and not already_shown_any
                    and not context.price_filter
                    and step4_usage_ctx
                    and not has_body_info
                    and not _history_asked_body_profile(context.history)
                ):
                    context.conversation_intent = "clarify"
                    context.clarify_topic = "body_profile"
                    context.active_category = history_cat_key
                    context.active_category_label = history_cat_label
                    context.active_product_names = []
                    context.excluded_product_names = []
                    context.is_vague_query = False
                    context.rewritten_queries = []
                    context.rewritten_query = ""
                    return context
                context.conversation_intent = "new_search"
                context.active_category = history_cat_key
                context.active_category_label = history_cat_label
                context.active_product_names = []
                context.excluded_product_names = (
                    _extract_shown_products_from_history(
                        context.history,
                        target_category=history_cat_key,
                        limit=40,
                    )
                    if not _SKU_PATTERN.search(cleaned) and not context.price_filter
                    else []
                )
                context.is_vague_query = False
                _carry_forward_same_category_traits(context, cleaned, history_cat_key)
                if has_body_info:
                    context.rewritten_queries = _build_body_tailored_queries(
                        history_cat_label,
                        step4_usage_ctx,
                        cleaned,
                        context.user_preferences,
                        query_count,
                        context.explicit_override_traits,
                    )
                    context.rewritten_query = context.rewritten_queries[0]
                    _apply_substyle_state(context, cleaned, query_count)
                    return context
                contextual_queries: list[str] = []
                active_colors = list(context.explicit_override_traits.get("colors") or [])
                color_phrase = " ".join(f"màu {c.lower()}" for c in active_colors)
                if color_phrase:
                    contextual_queries.append(
                        f"{history_cat_label} {color_phrase} {step4_usage_ctx}".strip()
                    )
                if context.price_filter:
                    prev_user_ctx = _extract_recent_user_modifiers(context.history, history_cat_key)
                    if prev_user_ctx:
                        if history_cat_label.casefold() in prev_user_ctx.casefold():
                            contextual_queries.append(prev_user_ctx)
                        else:
                            contextual_queries.append(f"{history_cat_label} {prev_user_ctx}")
                contextual_queries.extend([
                    f"{history_cat_label} {cleaned}",
                    f"{history_cat_label} nữ thiết kế",
                ])
                context.rewritten_queries = _dedupe_preserve_order(contextual_queries, query_count)
                context.rewritten_query = context.rewritten_queries[0]
                _apply_substyle_state(context, cleaned, query_count)
                return context

            # 5. Tìm kiếm mới (có hoặc chưa có danh mục cụ thể)
            in_initial_discovery = _is_in_initial_vague_discovery(context.history)
            user_usage_ctx = _extract_user_usage_context(cleaned, context.history)
            has_sku_in_msg = bool(_SKU_PATTERN.search(cleaned))
            if in_initial_discovery and not context.images and not msg_cat_key and not history_cat_key:
                heuristic_vague = True

            # Hỏi rõ mục đích sử dụng và số đo/vóc dáng TRƯỚC KHI gợi ý trang phục
            if msg_cat_key and not context.images and not has_sku_in_msg and not context.price_filter:
                if not user_usage_ctx and not _history_asked_occasion(context.history):
                    context.conversation_intent = "clarify"
                    context.clarify_topic = "occasion"
                    context.active_category = msg_cat_key
                    context.active_category_label = msg_cat_label
                    context.active_product_names = []
                    context.excluded_product_names = []
                    context.is_vague_query = False
                    context.rewritten_queries = []
                    context.rewritten_query = ""
                    return context
                if not has_body_info and not _history_asked_body_profile(context.history):
                    context.conversation_intent = "clarify"
                    context.clarify_topic = "body_profile"
                    context.active_category = msg_cat_key
                    context.active_category_label = msg_cat_label
                    context.active_product_names = []
                    context.excluded_product_names = []
                    context.is_vague_query = False
                    context.rewritten_queries = []
                    context.rewritten_query = ""
                    return context

            context.conversation_intent = "new_search"
            context.active_category = msg_cat_key
            context.active_category_label = msg_cat_label
            context.active_product_names = []
            context.excluded_product_names = (
                _extract_shown_products_from_history(
                    context.history,
                    target_category=msg_cat_key,
                    limit=40,
                )
                if msg_cat_key and not has_sku_in_msg and not context.price_filter
                else []
            )
            if msg_cat_key and msg_cat_key == history_cat_key:
                _carry_forward_same_category_traits(context, cleaned, msg_cat_key)
            prefs = context.user_preferences
            # Trường hợp 2 (Cá nhân hóa): đã có thông tin vóc dáng và khách nhờ tư vấn -> lấy thông tin đó để tư vấn ngay
            if has_body_info and _is_personalized_advice_request(cleaned):
                context.is_vague_query = False
                context.rewritten_queries = _build_body_tailored_queries(
                    msg_cat_label,
                    user_usage_ctx,
                    cleaned,
                    prefs,
                    query_count,
                    context.explicit_override_traits,
                )
                context.rewritten_query = context.rewritten_queries[0]
                _apply_substyle_state(context, cleaned, query_count)
                return context

            context.is_vague_query = heuristic_vague
            active_colors = list(context.explicit_override_traits.get("colors") or [])
            color_phrase = " ".join(f"màu {c.lower()}" for c in active_colors)
            fallback_queries: list[str] = []
            if msg_cat_label and color_phrase:
                fallback_queries.append(f"{msg_cat_label} {color_phrase} {user_usage_ctx}".strip())
            if msg_cat_key and user_usage_ctx and user_usage_ctx.casefold() not in cleaned.casefold():
                fallback_queries.append(f"{msg_cat_label} {user_usage_ctx}")
            fallback_queries.append(cleaned)
            if msg_cat_key == "set_bo":
                if re.search(
                    r"quần\s*(?:dài|ống\s*rộng|ống\s*suông|suông|tây|âu)",
                    cleaned,
                    re.IGNORECASE,
                ):
                    fallback_queries.insert(0, "Set bộ thiết kế áo và quần dài ống suông")
                elif re.search(r"chân\s*váy", cleaned, re.IGNORECASE):
                    fallback_queries.insert(0, "Set bộ thiết kế áo và chân váy midi")
            if (
                not msg_cat_key
                and prefs.confidence_level in ("medium", "high")
                and heuristic_vague
                and prefs.preferred_categories
            ):
                pref_hint = " ".join(
                    part
                    for part in (
                        prefs.preferred_categories[0],
                        prefs.preferred_lengths[0] if prefs.preferred_lengths else "",
                        prefs.preferred_fits[0] if prefs.preferred_fits else "",
                    )
                    if part
                )
                if pref_hint:
                    fallback_queries.append(pref_hint)
            context.rewritten_queries = _dedupe_preserve_order(fallback_queries, query_count)
            context.rewritten_query = context.rewritten_queries[0]
            _apply_substyle_state(context, cleaned, query_count)
            return context

        history_lines = "\n".join(
            f"{item['role']}: {item['text'][:600]}" for item in context.history[-10:]
        )
        prompt_parts = []
        if history_lines:
            prompt_parts.append(f"Lịch sử hội thoại gần đây:\n{history_lines}")
        prefs = context.user_preferences
        if prefs.confidence_level in ("medium", "high") and prefs.signal_summary:
            prompt_parts.append(
                "Hồ sơ sở thích khách hàng (chỉ lồng ghép khi câu hỏi chung chung; "
                "nếu Câu hỏi hiện tại chỉ định tiêu chí khác thì ưu tiên Câu hỏi hiện tại):\n"
                f"{prefs.signal_summary}"
            )
        prompt_parts.append(f"Câu hỏi hiện tại: {cleaned}")
        prompt = "\n\n".join(prompt_parts)

        system_prompt = REWRITE_SYSTEM_PROMPT.format(query_count=query_count)

        try:
            rewritten = await asyncio.wait_for(
                self.llm_client.generate(
                    messages=[{"role": "user", "content": prompt}],
                    system_prompt=system_prompt,
                    temperature=0.1,
                    max_tokens=380,
                    images=context.images or None,
                ),
                timeout=settings.rewrite_timeout,
            )
            intent, is_vague, active_products, queries, must_have_constraints = _parse_rewrite_output(
                rewritten or "", cleaned, query_count
            )
        except Exception as exc:
            logger.warning("RewriteWorker fallback to original query: %s", exc)
            must_have_constraints = []
            if _is_chitchat_message(cleaned, has_images=bool(context.images)):
                intent = "chitchat"
                is_vague = False
                active_products = []
                queries = []
            else:
                intent = "alternative" if is_alternative_hint else ("followup" if fallback_active else "new_search")
                is_vague = heuristic_vague
                active_products = fallback_active
                queries = [cleaned]

        if is_alternative_hint and intent == "new_search" and (
            not msg_cat_key or msg_cat_key == history_cat_key or has_reference_product
        ):
            intent = "alternative"

        if is_compare_hint and intent in ("new_search", "followup") and not is_alternative_hint:
            intent = "compare"

        if not active_products and fallback_active and intent not in ("alternative", "chitchat"):
            active_products = fallback_active
            if intent == "new_search":
                intent = "followup"

        if is_accessory_hint and intent != "chitchat":
            if is_custom_outfit:
                active_products = []
                queries = []
                intent = "followup"
            elif fallback_active:
                active_products = active_products or fallback_active
                intent = "followup"
            elif not active_products:
                queries = []
                intent = "followup"

        if context.images and _COMPARE_HINT_PATTERN.search(cleaned):
            intent = "compare"
            active_products = []
            queries = []

        if intent == "order_handoff" or is_order_handoff:
            history_interested = _collect_interested_products_from_history(cleaned, context.history)
            cleaned_cf = cleaned.casefold()
            explicit_llm_active = [
                p
                for p in (active_products or [])
                if not _is_non_product_label(p)
                and (
                    p.casefold() in cleaned_cf
                    or any(sku.casefold() in cleaned_cf for sku in _SKU_PATTERN.findall(p))
                )
            ]
            resolved_active = _dedupe_preserve_order(
                [p for p in (*(history_interested or []), *explicit_llm_active) if not _is_non_product_label(p)]
            )
            resolved_key = (
                msg_cat_key
                or (extract_primary_category(resolved_active[0])[0] if resolved_active else "")
                or history_cat_key
            )
            resolved_label = (
                msg_cat_label
                or (extract_primary_category(resolved_active[0])[1] if resolved_active else "")
                or history_cat_label
            )
            if resolved_active:
                context.handoff_to_staff = False
                context.handoff_reason = None
                context.conversation_intent = "order_confirm"
                context.active_category = resolved_key
                context.active_category_label = resolved_label
                context.is_vague_query = False
                context.active_product_names = resolved_active
                context.excluded_product_names = []
                context.category_exhausted = False
                context.rewritten_queries = []
                context.rewritten_query = ""
                return context
            context.handoff_to_staff = True
            context.handoff_reason = "order_intent"
            context.conversation_intent = "order_handoff"
            context.active_category = resolved_key
            context.active_category_label = resolved_label
            context.is_vague_query = False
            context.active_product_names = []
            context.excluded_product_names = []
            context.category_exhausted = False
            context.rewritten_queries = []
            context.rewritten_query = ""
            return context

        if clarify_topic and intent not in ("chitchat", "order_handoff") and (
            clarify_topic == "category_choice" or intent != "compare"
        ):
            intent = "clarify"

        has_body_info = _has_body_info_in_context(context, cleaned)
        user_usage_ctx = _extract_user_usage_context(cleaned, context.history)
        already_shown_any = bool(_extract_shown_products_from_history(context.history, limit=1))

        # Khi khách vừa trả lời câu hỏi vóc dáng (gửi số đo hoặc chọn bỏ qua), đảm bảo chuyển sang tìm kiếm thay vì kẹt clarify/chitchat.
        if (
            not clarify_topic
            and not context.images
            and _last_assistant_asked_body_profile(context.history)
            and (_is_skip_body_profile_reply(cleaned) or has_body_info)
            and intent in ("clarify", "chitchat")
        ):
            intent = "new_search"
            if not queries:
                prev_req = _extract_request_before_body_prompt(context.history)
                prev_cat_key, prev_cat_label = extract_requested_category(prev_req) if prev_req else ("", "")
                tailored_label = msg_cat_label or prev_cat_label or history_cat_label
                tailored_usage = _extract_user_usage_context(
                    f"{cleaned} {prev_req}".strip(), context.history
                )
                queries = _build_body_tailored_queries(
                    tailored_label,
                    tailored_usage,
                    cleaned if not _is_skip_body_profile_reply(cleaned) else prev_req,
                    context.user_preferences,
                    query_count,
                    context.explicit_override_traits,
                )

        is_visual_similarity_only = bool(
            context.images
            and re.search(r"giống|tương\s*tự|tìm\s*mẫu", cleaned, re.IGNORECASE)
            and not _is_personalized_advice_request(cleaned)
        )
        can_clarify_before_search = (
            intent in ("new_search", "followup")
            and not clarify_topic
            and not is_alternative_hint
            and not is_compare_hint
            and not is_accessory_hint
            and not fallback_active
            and not context.price_filter
            and not _SKU_PATTERN.search(cleaned)
            and not is_visual_similarity_only
            and not _is_skip_body_profile_reply(cleaned)
        )
        if (
            can_clarify_before_search
            and not context.images
            and (bool(msg_cat_key) or _is_personalized_advice_request(cleaned))
            and not user_usage_ctx
            and not _history_asked_occasion(context.history)
        ):
            intent = "clarify"
            clarify_topic = "occasion"
        elif (
            can_clarify_before_search
            and not has_body_info
            and not _history_asked_body_profile(context.history)
            and (
                bool(context.images)
                or _is_personalized_advice_request(cleaned)
                or bool(msg_cat_key)
                or (bool(history_cat_key) and not already_shown_any and bool(user_usage_ctx))
            )
        ):
            intent = "clarify"
            clarify_topic = "body_profile"

        if intent == "clarify":
            context.conversation_intent = "clarify"
            context.clarify_topic = clarify_topic or "general_advice"
            context.active_category = msg_cat_key or history_cat_key
            context.active_category_label = msg_cat_label or history_cat_label
            context.is_vague_query = False
            context.active_product_names = fallback_active if context.clarify_topic == "measurement" else []
            context.excluded_product_names = []
            context.category_exhausted = False
            context.rewritten_queries = []
            context.rewritten_query = ""
            return context

        if intent in ("compare", "chitchat"):
            if intent == "compare" and not context.images:
                compare_products = active_products or _resolve_compare_products(cleaned, context.history)
                if compare_products:
                    context.conversation_intent = "compare"
                    context.active_category = msg_cat_key or history_cat_key
                    context.active_category_label = msg_cat_label or history_cat_label
                    context.is_vague_query = False
                    context.active_product_names = compare_products
                    context.excluded_product_names = []
                    context.category_exhausted = False
                    context.rewritten_queries = _dedupe_preserve_order(compare_products, query_count)
                    context.rewritten_query = context.rewritten_queries[0]
                    return context
            context.conversation_intent = intent
            context.active_category = ""
            context.active_category_label = ""
            context.is_vague_query = False
            context.active_product_names = []
            context.excluded_product_names = []
            context.category_exhausted = False
            context.rewritten_queries = []
            context.rewritten_query = ""
            return context

        # Xác định active_category & excluded_product_names đồng bộ cho cả chế độ LLM rewrite
        resolved_key = msg_cat_key
        resolved_label = msg_cat_label
        if not resolved_key and intent in ("alternative", "followup"):
            resolved_key = history_cat_key
            resolved_label = history_cat_label
        effective_vague = (is_vague or heuristic_vague) and not resolved_key and not context.images
        if not resolved_key and not effective_vague and queries:
            resolved_key, resolved_label = extract_primary_category(queries[0])
        if (
            not resolved_key
            and not effective_vague
            and history_cat_key
            and not _GREETING_OR_CLOSING_PATTERN.match(cleaned)
        ):
            resolved_key = history_cat_key
            resolved_label = history_cat_label

        excluded_products: list[str] = []
        if intent == "alternative":
            alt_colors, usage_labels = _resolve_alternative_context(context, cleaned, resolved_key)
            excluded_products = _dedupe_preserve_order(
                [
                    *active_products,
                    *_extract_shown_products_from_history(
                        context.history,
                        target_category=resolved_key,
                        limit=40,
                    ),
                ],
                40,
            )
            constraint_phrase = " ".join(
                part
                for part in (
                    " ".join(must_have_constraints[:2]),
                    " ".join(f"màu {c.lower()}" for c in alt_colors),
                    usage_labels[0] if usage_labels else "",
                )
                if part
            ).strip()
            if resolved_label and constraint_phrase:
                lead_q = (
                    constraint_phrase
                    if resolved_label.casefold() in constraint_phrase.casefold()
                    else f"{resolved_label} {constraint_phrase}".strip()
                )
                queries = _dedupe_preserve_order([lead_q, *queries], query_count)
            elif resolved_label and not any(resolved_label.casefold() in q.casefold() for q in queries):
                queries = _dedupe_preserve_order([f"{resolved_label} nữ thiết kế", *queries], query_count)

        if intent == "new_search" and resolved_key and resolved_label:
            if not _SKU_PATTERN.search(cleaned):
                excluded_products = _extract_shown_products_from_history(
                    context.history,
                    target_category=resolved_key,
                    limit=40,
                )
            strict_long_pants = resolved_key == "quan_dai" and bool(
                re.search(
                    r"(?<!\w)quần\s*(?:dài|tây|âu|suông|ống\s*rộng|ống\s*suông)(?!\w)",
                    cleaned,
                    re.IGNORECASE,
                )
            )
            allowed_keys = (
                {"quan_dai", "quan_short"}
                if resolved_key == "quan_dai" and not strict_long_pants
                else {resolved_key}
            )
            filtered_queries = [
                q
                for q in queries
                if extract_primary_category(q)[0] in ("", *allowed_keys)
            ]
            if not any(extract_primary_category(q)[0] in allowed_keys for q in filtered_queries):
                filtered_queries = [
                    f"{resolved_label} nữ thiết kế thanh lịch",
                    f"{resolved_label} nữ tôn dáng mẫu mới",
                    *filtered_queries,
                ]
            queries = _dedupe_preserve_order(filtered_queries, query_count)

        if intent == "followup" and active_products:
            for prod in reversed(active_products):
                if not any(prod.casefold() in q.casefold() for q in queries):
                    queries = _dedupe_preserve_order([prod, *queries], query_count)

        context.conversation_intent = intent
        context.active_category = resolved_key
        context.active_category_label = resolved_label
        context.is_vague_query = effective_vague
        context.active_product_names = active_products if intent == "followup" else []
        context.reference_product_name = (
            reference_product_name if intent == "alternative" else ""
        )
        if intent == "alternative" and reference_product_name:
            excluded_products = _dedupe_preserve_order(
                [reference_product_name, *excluded_products], 40
            )
        context.excluded_product_names = excluded_products
        context.must_have_constraints = must_have_constraints
        context.constraints_unmatched = False
        context.category_exhausted = False
        context.rewritten_queries = queries
        context.rewritten_query = queries[0] if queries else ""
        _apply_substyle_state(context, trait_source_text, query_count)
        return context

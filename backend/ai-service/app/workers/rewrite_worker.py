import asyncio
import json
import logging
import re

from app.clients.llm_client import LLMClient
from app.core.config import settings
from app.core.prompts import REWRITE_SYSTEM_PROMPT
from app.schemas.context import PipelineContext
from app.services.user_preference_service import _FIT_RULES, _LENGTH_RULES
from app.workers.base import BaseWorker

logger = logging.getLogger(__name__)


_VALID_INTENTS = {"compare", "followup", "alternative", "new_search", "chitchat", "order_handoff", "clarify"}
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
    r"(?:mẫu|cái|bộ|sản\s*phẩm|chiếc)\s*(?:đầu\s*tiên|đầu\b|thứ\s*([1-5])|số\s*([1-5]))",
    re.IGNORECASE,
)

# Canonical category rules aligned with Qdrant product_type values (product_sync_worker.py)
_CATEGORY_CANONICAL_RULES: list[tuple[re.Pattern[str], str, str]] = [
    (
        re.compile(
            r"(?<!\w)(?:set\s*bộ|set\s*đồ|bộ\s*đồ|set\s*vest|set\s*váy|set\s*áo\s*khoác|set\s*áo|set\s*quần)(?!\w)",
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
        re.compile(r"(?<!\w)(?:quần\s*short|quần\s*sooc|quần\s*đùi)(?!\w)", re.IGNORECASE),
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
        re.compile(r"(?<!\w)(?:váy\s*đầm|váy\s*liền|đầm|(?<!chân\s)váy)(?!\w)", re.IGNORECASE),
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

_ALTERNATIVE_HINT_PATTERN = re.compile(
    r"(?:tư\s*vấn\s*(?:thêm\s*)?(?:mẫu|kiểu|bộ|cái|sp|sản\s*phẩm)\s*khác"
    r"|(?:cho\s*(?:mình|em|tôi)\s*)?(?:xem|gợi\s*ý|tìm|đổi)\s*(?:thêm\s*)?(?:mẫu|kiểu|bộ|cái|sp|sản\s*phẩm)\s*khác"
    r"|(?:còn|có)\s*(?:mẫu|kiểu|bộ|cái)\s*nào\s*khác"
    r"|(?:mẫu|kiểu|bộ|cái)\s*(?:nào\s*)?khác\b"
    r"|(?:mẫu|kiểu)\s*tương\s*tự"
    r"|xem\s*thêm\s*(?:mẫu|kiểu|vài\s*mẫu)"
    r"|chưa\s*ưng|không\s*ưng|không\s*thích|không\s*hợp|chưa\s*hợp"
    r"|(?:mỏng|dày|đắt|cao|ngắn|dài|rộng|chật|ôm|tối|sáng|già|trẻ)\s*quá"
    r"|(?:rẻ|ấm|dày|mát|dài|ngắn|rộng|ôm|tối|sáng|trẻ\s*trung|thanh\s*lịch|đơn\s*giản|nổi\s*bật)\s*hơn"
    r"|màu\s*khác)",
    re.IGNORECASE,
)

_ALTERNATIVE_FILLER_PATTERN = re.compile(
    r"\b(?:tư\s*vấn|gợi\s*ý|cho\s*mình|cho\s*em|cho\s*tôi|xem\s*thêm|xem|tìm|đổi|thêm|mẫu|kiểu|bộ|cái|sản\s*phẩm|khác|nào|có|còn|không|nhé|nha|nhỉ|đi|ạ|với|giúp\s*mình|giúp\s*em|giúp|mình|em|shop|selene)\b",
    re.IGNORECASE,
)

_FOLLOWUP_HINT_PATTERN = re.compile(
    r"(?:^\[Về\s+sản\s+phẩm:"
    r"|^(?:vậy|thế|còn|nếu|nhưng|mà|cho\s+hỏi|hỏi\s+thêm)?\s*(?:nếu\s+)?(?:\d+\s*kg|\d+\s*cm|1m\d{1,2}|size\b|màu\b|giá\b|mẫu\s*(?:này|đó)|cái\s*(?:này|đó)|sản\s*phẩm\s*(?:này|đó)|nó\b)"
    r"|tư\s*vấn\s*(?:kỹ|chi\s*tiết)\s*hơn"
    r"|tư\s*vấn\s*chọn\s*size|chọn\s*size\s*giúp|mặc\s*size\s*nào|vừa\s*size\s*nào"
    r"|lên\s*đơn|chốt\s*(?:đơn|mẫu)|đặt\s*(?:hàng|mua)"
    r"|(?:cao\s*1m\d{1,2}|1m\d{1,2}\s*(?:nặng\s*)?\d+\s*kg|\d+\s*kg\s*(?:mặc|vừa|size))"
    r"|gợi\s*ý\s*(?:cách\s*)?phối\s*đồ|phối\s*(?:với|cùng)\s*(?:gì|đồ\s*gì)"
    r"|(?:mẫu|cái|bộ)\s*(?:đầu\s*tiên|đầu\b|thứ\s*[1-5]|số\s*[1-5]))",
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
    r"|(?:mẫu|cái|bộ|sản\s*phẩm|chiếc)\s*(?:đầu\s*tiên|đầu\b|thứ\s*[1-5]|số\s*[1-5]))",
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
    (re.compile(r"tiệc\s*cưới|đám\s*cưới", re.IGNORECASE), "đi tiệc cưới"),
    (re.compile(r"tiệc\s*tối|dạ\s*tiệc|\bgala\b", re.IGNORECASE), "tiệc tối / dạ tiệc"),
    (re.compile(r"dự\s*tiệc|đi\s*tiệc|sự\s*kiện|khai\s*trương|sinh\s*nhật", re.IGNORECASE), "dự tiệc / sự kiện"),
    (re.compile(r"phỏng\s*vấn", re.IGNORECASE), "đi phỏng vấn"),
    (re.compile(r"đi\s*làm|công\s*sở|văn\s*phòng|đi\s*họp", re.IGNORECASE), "đi làm / công sở"),
    (re.compile(r"đi\s*chơi|cafe|cà\s*phê|dạo\s*phố|hẹn\s*hò", re.IGNORECASE), "đi chơi / cafe / hẹn hò"),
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

_COMPARE_HINT_PATTERN = re.compile(
    r"(?:so\s*sánh|nên\s+(?:chọn|mặc)\s+(?:bộ|mẫu|cái|màu|váy|áo|đầm)\s*nào|(?:bộ|mẫu|cái|màu)\s+nào\s+(?:hợp|đẹp|tốt|ổn)\s*hơn|chọn\s+giúp|giữa\s+.+\s+(?:và|với|hay)\s+)",
    re.IGNORECASE,
)

_VAGUE_QUERY_PATTERN = re.compile(
    r"(?:tư\s*vấn\s*(?:(?:cho|giúp)\s*(?:mình|em|tôi)\s*)?(?:bộ\s*)?(?:đồ|trang\s*phục)?(?:\s*(?:cho|giúp)\s*(?:mình|em|tôi))?"
    r"|hôm\s*nay\s*mặc\s*gì"
    r"|shop\s*có\s*(?:đồ|mẫu)\s*gì"
    r"|gợi\s*ý\s*(?:(?:cho|giúp)\s*(?:mình|em|tôi)\s*)?(?:vài\s*mẫu|đồ)?(?:\s*(?:cho|giúp)\s*(?:mình|em|tôi))?)\s*$",
    re.IGNORECASE,
)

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
    r"|hủy\s*đơn"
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
    r"|đặt\s*(?:đơn|hàng|mua|luôn|ngay|(?:giúp|cho)\s*(?:mình|em|tôi)|(?:mẫu|cái|bộ|set|chiếc|sản\s*phẩm)\s*(?:này|đó|trên|đầu|thứ\s*[1-5]|số\s*[1-5])|\d+\s*(?:cái|bộ|set|chiếc|mẫu)|size\s*\d+)"
    r"|(?:cho\s*(?:mình|em|tôi)|mình|em|tôi)\s*đặt\s+(?:mẫu|cái|bộ|set|chiếc|em\s*này|\d+)"
    r"|mua\s*(?:luôn|ngay|(?:mẫu|cái|bộ|set|chiếc|sản\s*phẩm)\s*(?:này|đó|trên|đầu|thứ\s*[1-5]|số\s*[1-5]))"
    r"|(?:mình|em|tôi|cho\s*(?:mình|em|tôi))\s*lấy\s*(?:(?:mẫu|cái|bộ|set|chiếc|sản\s*phẩm)\s*(?:này|đó|trên|đầu|thứ\s*[1-5]|số\s*[1-5])|em\s*này|\d+\s*(?:cái|bộ|set|chiếc|mẫu)|size\s*\d+|màu\s+\w+|luôn|ngay)"
    r"|(?:ship|giao\s*hàng|gửi\s*hàng)\s*(?:cho\s*(?:mình|em|tôi)|giúp\s*(?:mình|em|tôi)|luôn|ngay|(?:mẫu|bộ|cái|set)\s*(?:này|đó))"
    r"|(?:thanh\s*toán|chuyển\s*khoản)\s*(?:luôn|ngay|giúp\s*(?:mình|em|tôi)|nhé|nha|ạ)"
    r")",
    re.IGNORECASE,
)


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
    r"chính\s*sách\s*(?:đổi|trả|bảo\s*hành)|đổi\s*trả|đổi\s*size|bảo\s*hành|"
    r"cách\s*(?:đặt\s*hàng|mua\s*hàng|thanh\s*toán)|phương\s*thức\s*thanh\s*toán|"
    r"địa\s*chỉ\s*shop|cửa\s*hàng\s*ở\s*đâu|giờ\s*mở\s*cửa|mấy\s*giờ\s*(?:mở|đóng)\s*cửa)",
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


def _is_order_handoff_message(cleaned: str) -> bool:
    """Return True when the customer expresses clear order-closing / checkout intent."""
    if not cleaned:
        return False
    if _ORDER_HANDOFF_EXCLUDE_PATTERN.search(cleaned):
        return False
    return bool(_ORDER_HANDOFF_PATTERN.search(cleaned))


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


def extract_all_categories(text: str) -> list[tuple[str, str]]:
    """Extract distinct non-overlapping canonical (category_key, category_label) pairs in appearance order."""
    if not text:
        return []
    occupied: list[tuple[int, int]] = []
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


def _extract_explicit_traits(text: str) -> dict[str, list[str]]:
    lowered = (text or "").casefold()
    lengths = [label for pattern, label in _LENGTH_RULES if re.search(pattern, lowered)]
    fits = [label for pattern, label in _FIT_RULES if re.search(pattern, lowered)]
    traits: dict[str, list[str]] = {}
    if lengths:
        traits["lengths"] = list(dict.fromkeys(lengths))
    if fits:
        traits["fits"] = list(dict.fromkeys(fits))
    return traits


def _dedupe_preserve_order(items: list[str], limit: int) -> list[str]:
    deduped: list[str] = []
    seen: set[str] = set()
    for item in items:
        normalized = " ".join(str(item).split())
        key = normalized.lower()
        if normalized and key not in seen:
            seen.add(key)
            deduped.append(normalized)
        if len(deduped) >= limit:
            break
    return deduped


def _extract_products_from_text(text: str) -> list[str]:
    found: list[str] = []
    if not text:
        return found
    for match in _BOLD_PRODUCT_PATTERN.findall(text):
        cleaned = " ".join(match.split()).strip(" :.-")
        if len(cleaned) >= 4 and not _is_non_product_label(cleaned):
            found.append(cleaned)
    for match in _LIST_PRODUCT_PATTERN.findall(text):
        cleaned = " ".join(match.split()).strip(" :.-")
        if len(cleaned) >= 4 and not _is_non_product_label(cleaned):
            found.append(cleaned)
    if not found:
        for sku in _SKU_PATTERN.findall(text):
            found.append(sku)
    return _dedupe_preserve_order(found, 15)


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
    limit: int = 15,
) -> list[str]:
    """Collect products already suggested across recent assistant turns (for 'alternative' exclusion)."""
    collected: list[str] = []
    for item in reversed(history[-10:]):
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
    return labels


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

    ord_match = _ORDINAL_PRODUCT_PATTERN.search(cleaned)
    if ord_match:
        idx_str = ord_match.group(1) or ord_match.group(2)
        idx = int(idx_str) - 1 if idx_str else 0
        if 0 <= idx < len(recent_products):
            return [recent_products[idx]]

    return recent_products[:4]


def _parse_rewrite_output(
    raw: str,
    fallback_query: str,
    max_queries: int,
) -> tuple[str, bool, list[str], list[str]]:
    """Parse structured JSON {intent, is_vague, active_products, queries} or legacy query list."""
    text = raw.strip()
    if not text:
        return "new_search", False, [], [fallback_query]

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
                active_products = (
                    _dedupe_preserve_order(
                        [
                            str(x)
                            for x in raw_active
                            if str(x).strip() and not _is_non_product_label(str(x))
                        ],
                        4,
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
                return intent, (False if intent == "clarify" else is_vague), active_products, (
                    [] if intent in ("compare", "chitchat", "order_handoff", "clarify") else (queries or [fallback_query])
                )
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
    return "new_search", False, [], queries


class RewriteWorker(BaseWorker):
    """Analyzes conversation context and rewrites the user question into Qdrant queries."""

    def __init__(self, llm_client: LLMClient) -> None:
        self.llm_client = llm_client

    async def run(self, context: PipelineContext) -> PipelineContext:
        from app.services.styling_planner import try_plan
        if await try_plan(context, self.llm_client):
            return context
        cleaned = " ".join(context.original_message.split())
        context.explicit_override_traits = _extract_explicit_traits(cleaned)
        context.clarify_topic = ""
        context.price_filter = _extract_price_filter(cleaned)
        context.handoff_to_staff = False
        context.handoff_reason = None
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
        heuristic_vague = bool(_VAGUE_QUERY_PATTERN.search(cleaned))
        is_order_handoff = _is_order_handoff_message(cleaned)
        msg_cat_key, msg_cat_label = extract_primary_category(cleaned)
        history_cat_key, history_cat_label = _extract_recent_category_from_history(context.history)
        is_alternative_hint = bool(_ALTERNATIVE_HINT_PATTERN.search(cleaned))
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

        is_followup_hint = (
            bool(_FOLLOWUP_HINT_PATTERN.search(cleaned) or is_accessory_hint or is_order_handoff)
            and not is_alternative_hint
        )
        fallback_active = (
            _resolve_followup_products(cleaned, context.history)
            if is_followup_hint and not is_custom_outfit
            else []
        )

        # Bỏ bước gọi LLM viết lại câu hỏi với tin nhắn chỉ có chữ (tiết kiệm 1 lượt gọi LLM).
        # Vẫn dùng LLM khi có ảnh vì cần hiểu ảnh để tạo truy vấn tìm kiếm.
        use_llm_rewrite = self.llm_client.is_configured() and (
            settings.rewrite_llm_enabled or bool(context.images)
        )
        if not use_llm_rewrite:
            context.category_exhausted = False

            # 0. Khách có ý định chốt đơn / lên đơn -> chuyển sang nhân viên hỗ trợ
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
                context.handoff_to_staff = True
                context.handoff_reason = "order_intent"
                context.conversation_intent = "followup" if fallback_active else "order_handoff"
                context.active_category = resolved_key
                context.active_category_label = resolved_label
                context.active_product_names = fallback_active
                context.excluded_product_names = []
                context.is_vague_query = False
                context.rewritten_queries = (
                    _dedupe_preserve_order([*fallback_active, cleaned], query_count)
                    if fallback_active
                    else []
                )
                context.rewritten_query = (
                    context.rewritten_queries[0] if context.rewritten_queries else ""
                )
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
            if _is_chitchat_message(cleaned, has_images=bool(context.images)):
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

            # 2. Khách muốn xem mẫu khác / thay thế / chê mẫu vừa gợi ý
            if is_alternative_hint and (not msg_cat_key or msg_cat_key == history_cat_key):
                resolved_key = msg_cat_key or history_cat_key
                resolved_label = msg_cat_label or history_cat_label
                shown_products = _extract_shown_products_from_history(
                    context.history,
                    target_category=resolved_key,
                    limit=15,
                )
                context.conversation_intent = "alternative"
                context.active_category = resolved_key
                context.active_category_label = resolved_label
                context.active_product_names = []
                context.excluded_product_names = shown_products
                context.is_vague_query = not bool(resolved_key)

                alt_queries: list[str] = []
                modifier = _clean_alternative_modifier(cleaned)
                if resolved_label:
                    if modifier:
                        alt_queries.append(f"{resolved_label} {modifier}")
                    prev_user_ctx = _extract_recent_user_modifiers(context.history, resolved_key)
                    if prev_user_ctx and resolved_label.casefold() in prev_user_ctx.casefold():
                        alt_queries.append(prev_user_ctx)
                    elif prev_user_ctx:
                        alt_queries.append(f"{resolved_label} {prev_user_ctx}")
                    alt_queries.append(f"{resolved_label} nữ thiết kế")
                    alt_queries.append(f"{resolved_label} mẫu mới thanh lịch trẻ trung")
                else:
                    alt_queries.append(cleaned)

                context.rewritten_queries = _dedupe_preserve_order(alt_queries, query_count)
                context.rewritten_query = context.rewritten_queries[0]
                return context

            # 3. Hỏi tiếp về sản phẩm đang tư vấn (size, cân nặng, mẫu số 2, [Về sản phẩm: ...])
            if fallback_active:
                resolved_key = msg_cat_key or extract_primary_category(fallback_active[0])[0] or history_cat_key
                resolved_label = msg_cat_label or extract_primary_category(fallback_active[0])[1] or history_cat_label
                context.conversation_intent = "followup"
                context.active_category = resolved_key
                context.active_category_label = resolved_label
                context.active_product_names = fallback_active
                context.excluded_product_names = []
                context.is_vague_query = False
                fallback_queries = [*fallback_active, cleaned]
                context.rewritten_queries = _dedupe_preserve_order(fallback_queries, query_count)
                context.rewritten_query = context.rewritten_queries[0]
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

            # 4. Câu trả lời ngắn bổ sung tiêu chí cho loại đồ đang hỏi ở lượt trước (vd: "Đi làm / Công sở", "Tông tối", "Dáng dài", "500k - 1 triệu")
            if (
                not msg_cat_key
                and history_cat_key
                and not heuristic_vague
                and not _GREETING_OR_CLOSING_PATTERN.match(cleaned)
                and len(cleaned) <= 70
            ):
                context.conversation_intent = "new_search"
                context.active_category = history_cat_key
                context.active_category_label = history_cat_label
                context.active_product_names = []
                context.excluded_product_names = []
                context.is_vague_query = False
                contextual_queries: list[str] = []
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
                return context

            # 5. Tìm kiếm mới (có hoặc chưa có danh mục cụ thể)
            context.conversation_intent = "new_search"
            context.active_category = msg_cat_key
            context.active_category_label = msg_cat_label
            context.active_product_names = []
            context.excluded_product_names = []
            context.is_vague_query = heuristic_vague
            fallback_queries = [cleaned]
            prefs = context.user_preferences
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
                    max_tokens=320,
                    images=context.images or None,
                ),
                timeout=settings.rewrite_timeout,
            )
            intent, is_vague, active_products, queries = _parse_rewrite_output(
                rewritten or "", cleaned, query_count
            )
        except Exception as exc:
            logger.warning("RewriteWorker fallback to original query: %s", exc)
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

        if is_alternative_hint and intent == "new_search" and (not msg_cat_key or msg_cat_key == history_cat_key):
            intent = "alternative"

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
            resolved_active = [
                p for p in (active_products or fallback_active) if not _is_non_product_label(p)
            ]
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
            context.handoff_to_staff = True
            context.handoff_reason = "order_intent"
            context.conversation_intent = "followup" if resolved_active else "order_handoff"
            context.active_category = resolved_key
            context.active_category_label = resolved_label
            context.is_vague_query = False
            context.active_product_names = resolved_active
            context.excluded_product_names = []
            context.category_exhausted = False
            context.rewritten_queries = (
                _dedupe_preserve_order([*resolved_active, cleaned], query_count)
                if resolved_active
                else []
            )
            context.rewritten_query = (
                context.rewritten_queries[0] if context.rewritten_queries else ""
            )
            return context

        if clarify_topic and intent not in ("chitchat", "compare", "order_handoff"):
            intent = "clarify"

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
        if not resolved_key and queries:
            resolved_key, resolved_label = extract_primary_category(queries[0])

        excluded_products: list[str] = []
        if intent == "alternative":
            excluded_products = _dedupe_preserve_order(
                [
                    *active_products,
                    *_extract_shown_products_from_history(
                        context.history,
                        target_category=resolved_key,
                        limit=15,
                    ),
                ],
                15,
            )
            if resolved_label and not any(resolved_label.casefold() in q.casefold() for q in queries):
                queries = _dedupe_preserve_order([f"{resolved_label} nữ thiết kế", *queries], query_count)

        if intent == "followup" and active_products:
            for prod in reversed(active_products):
                if not any(prod.casefold() in q.casefold() for q in queries):
                    queries = _dedupe_preserve_order([prod, *queries], query_count)

        context.conversation_intent = intent
        context.active_category = resolved_key
        context.active_category_label = resolved_label
        context.is_vague_query = is_vague or heuristic_vague
        context.active_product_names = active_products if intent == "followup" else []
        context.excluded_product_names = excluded_products
        context.category_exhausted = False
        context.rewritten_queries = queries
        context.rewritten_query = queries[0] if queries else ""
        return context

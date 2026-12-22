import asyncio
import logging
import math
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from app.clients.memory_client import MemoryClient
from app.core.config import settings
from app.schemas.context import UserPreferenceProfile
from app.services.feedback_service import FeedbackService, extract_negative_traits_from_texts

logger = logging.getLogger(__name__)

_LENGTH_RULES: list[tuple[str, str]] = [
    (r"\bmidi\b|ngang\s+gối|qua\s+gối", "midi"),
    (r"\bngắn\b|\bmini\b|trên\s+gối|croptop|crop\s*top|\bshort\b|\bsooc\b", "ngan"),
    (r"\bdài\b|\bmaxi\b|chấm\s+gót", "dai"),
]

_FIT_RULES: list[tuple[str, str]] = [
    (r"\bôm\b|\bbody\b|bodycon|\bbó\b|chiết\s+eo", "om"),
    (r"\bxòe\b|chữ\s*a|\bbồng\b|xếp\s+ly|đuôi\s+cá", "xoe"),
    (r"\bsuông\b|\brộng\b|oversize|babydoll|thoải\s+mái", "suong"),
]

_STYLE_RULES: list[tuple[str, str]] = [
    (r"công\s+sở|văn\s+phòng|thanh\s+lịch|\bvest\b|sơ\s+mi", "cong_so"),
    (r"năng\s+động|trẻ\s+trung|thể\s+thao|dạo\s+phố|\bjean|\bshort\b|\bsooc\b", "nang_dong"),
    (r"nữ\s+tính|dịu\s+dàng|bánh\s+bèo|hoa\s+nhí|\bbèo\b|\bren\b", "nu_tinh"),
    (r"dự\s+tiệc|sang\s+trọng|quyến\s+rũ|dạ\s+hội", "du_tiec"),
    (r"đi\s+biển|du\s+lịch|\bmaxi\b", "di_bien"),
]

_CATEGORY_RULES: list[tuple[str, str]] = [
    (r"chân\s+váy", "Chân váy"),
    (r"\bđầm\b|\bvấy\b|\bvay\b|váy", "Đầm / Váy"),
    (r"áo\s+sơ\s+mi|sơ\s+mi", "Áo sơ mi"),
    (r"áo\s+khoác|\bvest\b|blazer|măng\s+tô", "Áo khoác"),
    (r"áo\s+thun|áo\s+kiểu|croptop|\báo\b", "Áo"),
    (r"quần\s+short|quần\s+sooc", "Quần short"),
    (r"\bquần\b", "Quần"),
    (r"set\s*bộ|set\s+đồ", "Set bộ"),
]

_COLOR_RULES: list[tuple[str, str]] = [
    (r"\bđen\b", "Đen"),
    (r"\btrắng\b|\bkem\b", "Trắng"),
    (r"\bbe\b|\bnude\b", "Be"),
    (r"\bđỏ\b", "Đỏ"),
    (r"\bhồng\b", "Hồng"),
    (r"\bxanh\s+lá\b", "Xanh lá"),
    (r"\bxanh\b", "Xanh"),
    (r"\bvàng\b", "Vàng"),
    (r"\bnâu\b", "Nâu"),
    (r"\bxám\b|\bghi\b", "Xám"),
    (r"\btím\b", "Tím"),
    (r"\bcam\b", "Cam"),
    (r"\bpastel\b|tông\s+sáng|màu\s+sáng", "Màu sáng"),
    (r"tông\s+tối|màu\s+tối|trung\s+tính", "Màu tối / trung tính"),
]

_OCCASION_HINT_RE = re.compile(
    r"đi\s+làm|công\s+sở|đi\s+học|đi\s+chơi|dạo\s+phố|cafe|cà\s+phê|dự\s+tiệc|tiệc\s+cưới|đi\s+biển|du\s+lịch|mặc\s+nhà",
    re.IGNORECASE,
)
_MATERIAL_HINT_RE = re.compile(
    r"\bvoan\b|\blụa\b|\bdenim\b|\bjean|\btweed\b|\bren\b|\bthô\b|\blinen\b|\bcotton\b|vải\s+dạ|chất\s+mát",
    re.IGNORECASE,
)

_BODY_SHAPE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"đồng\s*hồ\s*cát", re.IGNORECASE), "Đồng hồ cát"),
    (re.compile(r"(?:dáng\s*)?quả\s*lê", re.IGNORECASE), "Quả lê"),
    (re.compile(r"(?:dáng\s*)?quả\s*táo", re.IGNORECASE), "Quả táo"),
    (re.compile(r"(?:dáng\s*)?(?:hình\s*)?chữ\s*nhật", re.IGNORECASE), "Hình chữ nhật"),
    (re.compile(r"(?:dáng\s*)?tam\s*giác\s*ngược", re.IGNORECASE), "Tam giác ngược"),
]

_SKIN_TONE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"trắng\s*hồng", re.IGNORECASE), "Trắng hồng"),
    (re.compile(r"trắng\s*sáng|da\s*(?:rất\s*)?(?:trắng|sáng)", re.IGNORECASE), "Trắng sáng"),
    (re.compile(r"vàng\s*ấm|da\s*vàng", re.IGNORECASE), "Vàng ấm"),
    (re.compile(r"da\s*(?:hơi\s*)?ngăm|\bngăm(?:\s*đen)?\b", re.IGNORECASE), "Ngăm"),
    (re.compile(r"(?:da|tông\s*da|tone\s*da)\s*trung\s*bình", re.IGNORECASE), "Trung bình"),
]

_BODY_CONCERN_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"bụng\s*(?:dưới|to|hơi\s*to|bự)|mỡ\s*bụng|che\s*bụng", re.IGNORECASE), "Che bụng dưới"),
    (re.compile(r"bắp\s*tay\s*(?:to|hơi\s*to|thô)|che\s*(?:bắp\s*)?tay", re.IGNORECASE), "Che bắp tay to"),
    (re.compile(r"vai\s*(?:rộng|to|thô|ngang)", re.IGNORECASE), "Cân đối vai rộng"),
    (re.compile(r"(?:bắp\s*)?đùi\s*(?:to|hơi\s*to)|che\s*đùi", re.IGNORECASE), "Che đùi to"),
    (re.compile(r"(?:hông|mông)\s*(?:to|rộng|đầy)", re.IGNORECASE), "Cân đối hông to"),
    (re.compile(r"chân\s*ngắn|nấm\s*lùn|hack\s*(?:dáng|chiều\s*cao)|trông\s*cao\s*hơn", re.IGNORECASE), "Kéo dài chân / hack chiều cao"),
    (re.compile(r"eo\s*(?:to|bánh\s*mì)|không\s*có\s*eo|ít\s*eo", re.IGNORECASE), "Tạo điểm nhấn vòng eo"),
    (re.compile(r"(?:vòng\s*1|ngực)\s*(?:nhỏ|khiêm\s*tốn)", re.IGNORECASE), "Tạo độ đầy đặn phần ngực"),
    (re.compile(r"(?:vòng\s*1|ngực)\s*(?:lớn|to|đầy)", re.IGNORECASE), "Cân đối vòng 1"),
    (re.compile(r"(?:người\s*)?(?:hơi\s*)?(?:gầy|ốm|mảnh\s*khảnh)", re.IGNORECASE), "Tạo cảm giác đầy đặn hơn"),
    (re.compile(r"mũm\s*mĩm|tròn\s*(?:người|trịa)|đầy\s*đặn|muốn\s*thon\s*gọn", re.IGNORECASE), "Tạo hiệu ứng thon gọn"),
]

_HEIGHT_M_RE = re.compile(r"\b1\s*m\s*(\d{1,2})\b", re.IGNORECASE)
_HEIGHT_CM_RE = re.compile(r"(?:cao\s*)?(1[3-9]\d|20\d)\s*cm\b|\bcao\s*(1[3-9]\d|20\d)\b", re.IGNORECASE)
_WEIGHT_RE = re.compile(
    r"(?:nặng\s*)?(\d{2,3}(?:[.,]\d)?)\s*(?:kg|ký|cân)\b|\bnặng\s*(\d{2,3}(?:[.,]\d)?)\b",
    re.IGNORECASE,
)
_THREE_MEAS_RE = re.compile(
    r"(?:(?:3\s*vòng|ba\s*vòng|số\s*đo)\s*[:\-]?\s*)?(\d{2,3})\s*[-/]\s*(\d{2,3})\s*[-/]\s*(\d{2,3})\b",
    re.IGNORECASE,
)
_BUST_RE = re.compile(r"(?:vòng\s*(?:ngực|1)|ngực)\s*[:\-]?\s*(\d{2,3}(?:[.,]\d)?)\s*(?:cm)?", re.IGNORECASE)
_WAIST_RE = re.compile(r"(?:vòng\s*(?:eo|2)|eo)\s*[:\-]?\s*(\d{2,3}(?:[.,]\d)?)\s*(?:cm)?", re.IGNORECASE)
_HIP_RE = re.compile(r"(?:vòng\s*(?:hông|mông|3)|hông|mông)\s*[:\-]?\s*(\d{2,3}(?:[.,]\d)?)\s*(?:cm)?", re.IGNORECASE)


def _to_positive_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        num = float(str(val).replace(",", ".").strip())
        return num if num > 0 else None
    except (TypeError, ValueError):
        return None


def extract_body_info_from_texts(texts: list[str]) -> dict[str, Any]:
    """Extract height, weight, 3 measurements, body_shape, skin_tone, and body_concerns from user texts."""
    info: dict[str, Any] = {
        "height": None,
        "weight": None,
        "bust": None,
        "waist": None,
        "hip": None,
        "body_shape": "",
        "skin_tone": "",
        "body_concerns": [],
    }
    concerns_seen: set[str] = set()

    for raw in texts:
        text = (raw or "").strip()
        if not text:
            continue

        m_hm = _HEIGHT_M_RE.search(text)
        if m_hm:
            frac = m_hm.group(1)
            cm = 100 + (int(frac) * 10 if len(frac) == 1 else int(frac))
            if 130 <= cm <= 210:
                info["height"] = float(cm)
        else:
            m_hcm = _HEIGHT_CM_RE.search(text)
            if m_hcm:
                cm_val = _to_positive_float(m_hcm.group(1) or m_hcm.group(2))
                if cm_val and 130 <= cm_val <= 210:
                    info["height"] = cm_val

        m_w = _WEIGHT_RE.search(text)
        if m_w:
            w_val = _to_positive_float(m_w.group(1) or m_w.group(2))
            if w_val and 30 <= w_val <= 150:
                info["weight"] = w_val

        m_3 = _THREE_MEAS_RE.search(text)
        if m_3:
            b, w, h = (_to_positive_float(m_3.group(i)) for i in (1, 2, 3))
            if b and w and h and 55 <= b <= 140 and 45 <= w <= 130 and 65 <= h <= 150:
                info["bust"] = b
                info["waist"] = w
                info["hip"] = h

        m_b = _BUST_RE.search(text)
        if m_b:
            b_val = _to_positive_float(m_b.group(1))
            if b_val and 55 <= b_val <= 140:
                info["bust"] = b_val
        m_wa = _WAIST_RE.search(text)
        if m_wa:
            wa_val = _to_positive_float(m_wa.group(1))
            if wa_val and 45 <= wa_val <= 130:
                info["waist"] = wa_val
        m_hi = _HIP_RE.search(text)
        if m_hi:
            hi_val = _to_positive_float(m_hi.group(1))
            if hi_val and 65 <= hi_val <= 150:
                info["hip"] = hi_val

        for pattern, label in _BODY_SHAPE_PATTERNS:
            if pattern.search(text):
                info["body_shape"] = label
                break

        for pattern, label in _SKIN_TONE_PATTERNS:
            if pattern.search(text):
                info["skin_tone"] = label
                break

        for pattern, label in _BODY_CONCERN_PATTERNS:
            if pattern.search(text) and label not in concerns_seen:
                concerns_seen.add(label)
                info["body_concerns"].append(label)

    return info


def _estimate_selene_size(
    weight: float | None,
    bust: float | None,
    waist: float | None,
    hip: float | None,
) -> str:
    """Estimate recommended Selene size (Size 2..10) from weight and/or 3 measurements."""
    size_order = ["Size 2", "Size 4", "Size 6", "Size 8", "Size 10"]
    candidates: list[int] = []

    def _bucket(val: float | None, thresholds: tuple[float, float, float, float]) -> int | None:
        if val is None:
            return None
        for idx, upper in enumerate(thresholds):
            if val <= upper:
                return idx
        return 4

    for val, bounds in (
        (weight, (49.0, 59.0, 69.0, 79.0)),
        (bust, (84.0, 88.0, 92.0, 96.0)),
        (waist, (68.0, 72.0, 76.0, 80.0)),
        (hip, (90.0, 94.0, 98.0, 102.0)),
    ):
        idx = _bucket(val, bounds)
        if idx is not None:
            candidates.append(idx)

    if not candidates:
        return ""
    # Pick the largest needed size so the garment fits comfortably across all measured zones.
    return size_order[max(candidates)]


def _extract_profile_usual_sizes(raw: Any) -> tuple[dict[str, Any] | list[str] | None, list[str]]:
    """Normalize usual_sizes JSONB from user_profiles into raw structure and flat size tokens."""
    if raw is None or raw == "":
        return None, []
    parsed = raw
    if isinstance(raw, str):
        try:
            import json
            parsed = json.loads(raw)
        except Exception:
            token = raw.strip()
            return ([token] if token else None), ([token] if token else [])
    if isinstance(parsed, dict):
        tokens = [str(v).strip() for v in parsed.values() if v is not None and str(v).strip()]
        return (parsed if parsed else None), tokens
    if isinstance(parsed, list):
        tokens = [str(v).strip() for v in parsed if v is not None and str(v).strip()]
        return (tokens if tokens else None), tokens
    return None, []


def _derive_body_styling_guidelines(
    height: float | None,
    weight: float | None,
    body_shape: str,
    skin_tone: str,
    body_concerns: list[str],
) -> tuple[list[str], list[str], list[str], list[str]]:
    """Derive human-readable body styling guidelines + recommended fits, lengths, and colors."""
    guidelines: list[str] = []
    rec_fits: list[str] = []
    rec_lengths: list[str] = []
    rec_colors: list[str] = []

    shape_cf = (body_shape or "").casefold()
    if "đồng hồ cát" in shape_cf:
        guidelines.append("Dáng đồng hồ cát: ưu tiên thiết kế chiết eo, phom ôm vừa hoặc dáng xòe nhẹ tôn đường cong cân đối.")
        rec_fits.extend(["om", "xoe"])
    elif "quả lê" in shape_cf:
        guidelines.append("Dáng quả lê (hông đầy, vai nhỏ): ưu tiên chân váy/đầm dáng chữ A hoặc xòe nhẹ cạp cao, áo có điểm nhấn phần vai/cổ để cân bằng tỷ lệ.")
        rec_fits.append("xoe")
    elif "quả táo" in shape_cf:
        guidelines.append("Dáng quả táo (thân trên/eo đầy): ưu tiên phom suông nhẹ hoặc chiết eo cao, cổ chữ V thanh thoát, tránh bó sát vòng eo.")
        rec_fits.append("suong")
    elif "chữ nhật" in shape_cf:
        guidelines.append("Dáng hình chữ nhật: ưu tiên thiết kế tạo điểm nhấn eo (chiết eo, đai thắt, xếp ly, dáng xòe chữ A) để tạo đường cong mềm mại.")
        rec_fits.append("xoe")
    elif "tam giác ngược" in shape_cf:
        guidelines.append("Dáng tam giác ngược (vai rộng, hông nhỏ): ưu tiên cổ V/cổ tròn mềm mại, kết hợp chân váy xòe/xếp ly hoặc quần ống rộng để cân bằng phần vai.")
        rec_fits.append("xoe")

    if height is not None:
        if height <= 155:
            guidelines.append("Chiều cao nhỏ nhắn (<=1m55): ưu tiên dáng ngắn trên gối hoặc cạp cao hack chân, tránh đầm quá dài rộng dễ nuốt dáng.")
            rec_lengths.append("ngan")
        elif height >= 168:
            guidelines.append("Chiều cao nổi bật (>=1m68): rất hợp dáng midi/dáng dài, đầm maxi hoặc quần ống suông thanh lịch.")
            rec_lengths.extend(["midi", "dai"])

    tone_cf = (skin_tone or "").casefold()
    if "trắng sáng" in tone_cf or "trắng hồng" in tone_cf:
        guidelines.append(f"Tông da {skin_tone}: hợp đa dạng bảng màu, đặc biệt nổi bật với pastel, đỏ, đen, xanh navy và kem.")
        rec_colors.extend(["Trắng", "Hồng", "Đen", "Xanh"])
    elif "vàng ấm" in tone_cf:
        guidelines.append("Tông da vàng ấm: rất tôn da với kem, be, nâu tây, đỏ gạch, xanh rêu, trắng ngà; nên hạn chế tông neon quá gắt.")
        rec_colors.extend(["Be", "Trắng", "Nâu", "Đỏ"])
    elif "ngăm" in tone_cf:
        guidelines.append("Tông da ngăm: cực kỳ nổi bật và sáng da với trắng, kem, be sáng, đỏ đô, xanh navy/cobalt; tránh tông xám bợt.")
        rec_colors.extend(["Trắng", "Be", "Đỏ", "Xanh"])
    elif "trung bình" in tone_cf:
        guidelines.append("Tông da trung bình: dễ mặc các gam trung tính thanh lịch (trắng, kem, be, đen, xanh navy, pastel dịu).")
        rec_colors.extend(["Trắng", "Be", "Đen", "Xanh"])

    for concern in body_concerns:
        c_cf = concern.casefold()
        if "bụng" in c_cf:
            guidelines.append("Khuyết điểm bụng dưới: ưu tiên dáng chữ A/suông nhẹ, cạp cao, chất vải đứng phom vừa phải để che bụng tinh tế.")
            if "xoe" not in rec_fits:
                rec_fits.append("xoe")
            if "suong" not in rec_fits:
                rec_fits.append("suong")
        elif "bắp tay" in c_cf:
            guidelines.append("Che bắp tay to: ưu tiên tay lỡ, tay bồng nhẹ hoặc tay cánh tiên thoáng mát, tránh sát nách bó sát.")
        elif "vai rộng" in c_cf:
            guidelines.append("Cân đối vai rộng: ưu tiên cổ chữ V hoặc cổ vuông mềm, tránh độn vai dày.")
        elif "đùi" in c_cf or "hông" in c_cf:
            guidelines.append("Che đùi/cân đối hông: ưu tiên chân váy chữ A, váy xòe midi hoặc quần ống suông rộng.")
            if "xoe" not in rec_fits:
                rec_fits.append("xoe")
        elif "chân ngắn" in c_cf or "hack chiều cao" in c_cf:
            guidelines.append("Kéo dài đôi chân: ưu tiên thiết kế cạp cao, váy dáng ngắn hoặc quần suông đồng màu.")
            if "ngan" not in rec_lengths:
                rec_lengths.append("ngan")
        elif "eo" in c_cf:
            guidelines.append("Tạo điểm nhấn eo: ưu tiên thiết kế chiết eo cao, đai thắt eo hoặc phom chữ A.")

    return (
        guidelines,
        list(dict.fromkeys(rec_fits)),
        list(dict.fromkeys(rec_lengths)),
        list(dict.fromkeys(rec_colors)),
    )


_SUPABASE_QUERY_TIMEOUT = 6.0
_SUPABASE_CONNECT_TIMEOUT = 4.0


def _build_supabase_config(url: str, key: str) -> tuple[str, dict[str, str]] | None:
    clean_url = (url or "").strip().rstrip("/")
    clean_key = (key or "").strip()
    if not clean_url or not clean_key:
        return None
    return (
        f"{clean_url}/rest/v1",
        {
            "apikey": clean_key,
            "Authorization": f"Bearer {clean_key}",
            "Accept": "application/json",
        },
    )


def _compute_age_group(dob_raw: Any) -> str:
    if not dob_raw:
        return ""
    try:
        dob_str = str(dob_raw).strip()[:10]
        birth = datetime.strptime(dob_str, "%Y-%m-%d")
        age = (datetime.now(timezone.utc).replace(tzinfo=None) - birth).days // 365
        if age < 18:
            return "<18"
        if age <= 24:
            return "18-24"
        if age <= 34:
            return "25-34"
        if age <= 44:
            return "35-44"
        return "45+"
    except Exception:
        return ""


def _top_keys(scores: dict[str, float], limit: int = 3, min_score: float = 1.0) -> list[str]:
    ranked = [
        (key, val)
        for key, val in scores.items()
        if val >= min_score and key
    ]
    ranked.sort(key=lambda item: item[1], reverse=True)
    return [key for key, _ in ranked[:limit]]


def _extract_context_signals(current_message: str, history: list[dict[str, str]] | None = None) -> dict[str, Any]:
    """Extract occasion, climate/weather, and season context from conversation + current date."""
    texts = [current_message or ""] + [
        str(h.get("text") or "")
        for h in (history or [])[-4:]
        if h.get("role") == "user"
    ]
    combined = " ".join(t for t in texts if t).strip()
    occasion = ""
    for pattern, label in (
        (r"đi\s+làm|công\s+sở|văn\s+phòng|họp|phỏng\s+vấn", "cong_so"),
        (r"dự\s+tiệc|tiệc\s+cưới|đám\s+cưới|ăn\s+hỏi|đính\s+hôn|party|tất\s+niên|giáng\s+sinh|noel|tết|tốt\s+nghiệp|kỷ\s+yếu|bế\s+giảng|khai\s+giảng|khai\s+trương|sinh\s+nhật|sự\s+kiện|họp\s+lớp|tân\s+gia|lễ\s+hội", "du_tiec"),
        (r"cà\s+phê|cafe|đi\s+chơi|dạo\s+phố|hẹn\s+hò|chụp\s+ảnh|chụp\s+hình", "di_choi"),
        (r"đi\s+biển|du\s+lịch|nghỉ\s+dưỡng|picnic", "du_lich"),
        (r"đi\s+học|sinh\s+viên", "di_hoc"),
        (r"mặc\s+nhà|ở\s+nhà", "mac_nha"),
    ):
        if re.search(pattern, combined, re.IGNORECASE):
            occasion = label
            break

    climate = ""
    for pattern, label in (
        (r"lạnh|mùa\s+đông|rét|gió\s+mùa|se\s+lạnh|thu\s+đông", "cold"),
        (r"nóng|mùa\s+hè|oi\s+bức|nắng|thoáng\s+mát", "hot"),
        (r"mưa|ẩm\s+ướt", "rain"),
        (r"giao\s+mùa|mùa\s+thu|mùa\s+xuân|mát\s+mẻ", "transition"),
    ):
        if re.search(pattern, combined, re.IGNORECASE):
            climate = label
            break

    month = datetime.now(timezone.utc).month
    if month in (11, 12, 1):
        season = "winter_festive"
    elif month in (2, 3, 4):
        season = "spring"
    elif month in (5, 6, 7, 8):
        season = "summer"
    else:
        season = "autumn"

    if not climate:
        climate = {"winter_festive": "transition", "spring": "transition", "summer": "hot", "autumn": "transition"}[season]

    return {
        "occasion": occasion,
        "climate": climate,
        "season": season,
    }


def _order_time_decay(created_at_raw: Any, half_life_days: float = 90.0) -> float:
    if not created_at_raw:
        return 1.0
    try:
        dt = datetime.fromisoformat(str(created_at_raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age_days = max((datetime.now(timezone.utc) - dt).total_seconds() / 86400.0, 0.0)
        return math.exp(-age_days / max(half_life_days, 1.0))
    except Exception:
        return 1.0


class UserPreferenceService:
    """Aggregates user fashion preferences from profile, orders, wishlist, searches, memory, and feedback."""

    def __init__(
        self,
        memory_client: MemoryClient | None = None,
        feedback_service: FeedbackService | None = None,
    ) -> None:
        self.memory_client = memory_client
        self.feedback_service = feedback_service or FeedbackService()
        self._auth_supabase_cfg = _build_supabase_config(
            settings.user_supabase_url or settings.auth_supabase_url,
            settings.user_supabase_key or settings.auth_supabase_key,
        )
        self._order_supabase_cfg = _build_supabase_config(
            settings.order_supabase_url,
            settings.order_supabase_key,
        )
        self._product_supabase_cfg = _build_supabase_config(
            settings.product_supabase_url or settings.supabase_url,
            settings.product_supabase_key or settings.supabase_key,
        )

    async def _rest_get(
        self,
        cfg: tuple[str, dict[str, str]] | None,
        table: str,
        params: dict[str, str] | list[tuple[str, str]],
        timeout: float = _SUPABASE_QUERY_TIMEOUT,
        client: httpx.AsyncClient | None = None,
        retries: int = 0,
    ) -> list[dict[str, Any]]:
        if not cfg:
            return []
        base_url, headers = cfg
        last_exc: Exception | None = None
        for attempt in range(retries + 1):
            try:
                if client is not None:
                    resp = await client.get(
                        f"{base_url}/{table}",
                        headers=headers,
                        params=params,
                        timeout=httpx.Timeout(timeout, connect=_SUPABASE_CONNECT_TIMEOUT),
                    )
                else:
                    async with httpx.AsyncClient(
                        timeout=httpx.Timeout(timeout, connect=_SUPABASE_CONNECT_TIMEOUT),
                        http2=False,
                    ) as temp_client:
                        resp = await temp_client.get(f"{base_url}/{table}", headers=headers, params=params)
                if resp.status_code >= 400:
                    logger.warning(
                        "Supabase GET %s failed with status %s: %s",
                        table,
                        resp.status_code,
                        resp.text[:200],
                    )
                    return []
                data = resp.json()
                return data if isinstance(data, list) else []
            except Exception as exc:
                last_exc = exc
                if attempt < retries:
                    await asyncio.sleep(0.2)
                    continue
        logger.warning("Supabase GET %s failed: %r", table, last_exc)
        return []

    async def get_user_profile_row(self, account_id: str) -> dict[str, Any]:
        """Fetch raw user_profiles row from auth Supabase for a given account_id."""
        if not account_id or not self._auth_supabase_cfg:
            return {}
        return await self._fetch_profile_async(account_id)

    async def _fetch_profile_async(
        self,
        account_id: str,
        client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        if not self._auth_supabase_cfg or not account_id:
            return {}
        rows = await self._rest_get(
            self._auth_supabase_cfg,
            "user_profiles",
            {
                "select": "gender,dob,height,weight,body_shape,bust,waist,hip,usual_sizes,skin_tone,body_concerns",
                "account_id": f"eq.{account_id}",
                "limit": "1",
            },
            client=client,
            retries=1,
        )
        return rows[0] if rows else {}

    async def _fetch_recent_orders_async(
        self,
        account_id: str,
        days: int = 180,
        client: httpx.AsyncClient | None = None,
    ) -> list[dict[str, Any]]:
        if not self._order_supabase_cfg or not account_id:
            return []
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        return await self._rest_get(
            self._order_supabase_cfg,
            "orders",
            [
                ("select", "order_id,status,created_at,order_items(product_id,product_name,size,color,unit_price,quantity)"),
                ("account_id", f"eq.{account_id}"),
                ("created_at", f"gte.{cutoff}"),
                ("status", "neq.cancelled"),
                ("order", "created_at.desc"),
                ("limit", "20"),
            ],
            client=client,
        )

    async def _fetch_products_by_ids_async(
        self,
        product_ids: list[str],
        client: httpx.AsyncClient | None = None,
    ) -> dict[str, dict[str, Any]]:
        clean_ids = [str(pid).strip() for pid in product_ids if str(pid).strip()]
        if not self._product_supabase_cfg or not clean_ids:
            return {}
        in_expr = ",".join(clean_ids)
        rows = await self._rest_get(
            self._product_supabase_cfg,
            "products",
            {
                "select": "product_id,product_name,description,original_price,discount_price,categories(name)",
                "product_id": f"in.({in_expr})",
            },
            client=client,
        )
        return {str(row["product_id"]): row for row in rows if row.get("product_id")}

    async def _fetch_wishlist_async(
        self,
        account_id: str,
        client: httpx.AsyncClient | None = None,
    ) -> list[dict[str, Any]]:
        wishlist_cfg = self._auth_supabase_cfg or self._product_supabase_cfg
        if not wishlist_cfg or not account_id:
            return []
        rows = await self._rest_get(
            wishlist_cfg,
            "user_wishlists",
            {
                "select": "product_id,created_at",
                "account_id": f"eq.{account_id}",
                "order": "created_at.desc",
                "limit": "20",
            },
            client=client,
        )
        pids = [str(r["product_id"]) for r in rows if r.get("product_id")]
        if not pids:
            return []
        product_map = await self._fetch_products_by_ids_async(pids, client=client)
        return [product_map[pid] for pid in pids if pid in product_map]

    async def _fetch_search_history_async(
        self,
        account_id: str,
        client: httpx.AsyncClient | None = None,
    ) -> list[dict[str, Any]]:
        search_cfg = self._auth_supabase_cfg or self._product_supabase_cfg
        if not search_cfg or not account_id:
            return []
        return await self._rest_get(
            search_cfg,
            "user_search_history",
            {
                "select": "keyword,filters_json,created_at",
                "account_id": f"eq.{account_id}",
                "order": "created_at.desc",
                "limit": "20",
            },
            client=client,
        )

    def _score_text(
        self,
        text: str,
        weight: float,
        category_scores: dict[str, float],
        style_scores: dict[str, float],
        length_scores: dict[str, float],
        fit_scores: dict[str, float],
        color_scores: dict[str, float],
    ) -> None:
        if not text:
            return
        lowered = text.casefold()
        for pattern, label in _CATEGORY_RULES:
            if re.search(pattern, lowered):
                category_scores[label] += weight
        for pattern, label in _STYLE_RULES:
            if re.search(pattern, lowered):
                style_scores[label] += weight
        for pattern, label in _LENGTH_RULES:
            if re.search(pattern, lowered):
                length_scores[label] += weight
        for pattern, label in _FIT_RULES:
            if re.search(pattern, lowered):
                fit_scores[label] += weight
        for pattern, label in _COLOR_RULES:
            if re.search(pattern, lowered):
                color_scores[label] += weight

    async def build_preferences(
        self,
        user_id: str | None = None,
        guest_context: dict[str, Any] | None = None,
        existing_memory: str | None = None,
        history: list[dict[str, str]] | None = None,
        current_message: str = "",
    ) -> UserPreferenceProfile:
        guest = guest_context or {}

        profile_row: dict[str, Any] = {}
        orders: list[dict[str, Any]] = []
        wishlist_products: list[dict[str, Any]] = []
        search_rows: list[dict[str, Any]] = []
        memory_text = (existing_memory or "").strip()

        feedback_summary: dict[str, Any] = {}
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(_SUPABASE_QUERY_TIMEOUT, connect=_SUPABASE_CONNECT_TIMEOUT),
            http2=False,
        ) as http_client:
            if user_id:
                tasks: list[Any] = [
                    self._fetch_profile_async(user_id, client=http_client),
                    self._fetch_recent_orders_async(user_id, client=http_client),
                    self._fetch_wishlist_async(user_id, client=http_client),
                    self._fetch_search_history_async(user_id, client=http_client),
                    self.feedback_service.get_user_feedback_summary(
                        account_id=user_id,
                        history=history,
                        current_message=current_message,
                    ),
                ]
                if not memory_text and self.memory_client and self.memory_client.is_configured():
                    tasks.append(
                        asyncio.wait_for(
                            self.memory_client.get_user_memory(user_id),
                            timeout=_SUPABASE_QUERY_TIMEOUT,
                        )
                    )
                results = await asyncio.gather(*tasks, return_exceptions=True)

                profile_row = results[0] if isinstance(results[0], dict) else {}
                orders = results[1] if isinstance(results[1], list) else []
                wishlist_products = results[2] if isinstance(results[2], list) else []
                search_rows = results[3] if isinstance(results[3], list) else []
                feedback_summary = results[4] if isinstance(results[4], dict) else {}
                if len(results) > 5 and isinstance(results[5], str):
                    memory_text = results[5].strip()
            else:
                feedback_summary = await self.feedback_service.get_user_feedback_summary(
                    account_id=None,
                    history=history,
                    current_message=current_message,
                )

            # Fallback/supplement for guest users (or logged-in users with local guest context)
            guest_wishlist_ids = [
                str(pid).strip() for pid in (guest.get("wishlist_ids") or []) if str(pid).strip()
            ]
            if guest_wishlist_ids and not wishlist_products:
                product_map = await self._fetch_products_by_ids_async(
                    guest_wishlist_ids[:20], client=http_client
                )
                wishlist_products = [product_map[pid] for pid in guest_wishlist_ids if pid in product_map]

        guest_wishlist_names = [
            str(name).strip() for name in (guest.get("wishlist_names") or []) if str(name).strip()
        ]
        guest_searches = [
            item for item in (guest.get("recent_searches") or []) if isinstance(item, dict)
        ]
        if guest_searches and not search_rows:
            search_rows = [
                {
                    "keyword": str(item.get("keyword") or "").strip(),
                    "filters_json": item.get("filters") or {},
                }
                for item in guest_searches[:20]
            ]

        category_scores: dict[str, float] = defaultdict(float)
        style_scores: dict[str, float] = defaultdict(float)
        length_scores: dict[str, float] = defaultdict(float)
        fit_scores: dict[str, float] = defaultdict(float)
        color_scores: dict[str, float] = defaultdict(float)
        size_counts: dict[str, int] = defaultdict(int)
        prices: list[float] = []
        sources_used: list[str] = []
        has_occasion_signal = False
        has_material_signal = False

        gender = str(profile_row.get("gender") or "").strip()
        age_group = _compute_age_group(profile_row.get("dob"))

        # Extract body profile from DB user_profiles
        db_height = _to_positive_float(profile_row.get("height"))
        db_weight = _to_positive_float(profile_row.get("weight"))
        db_bust = _to_positive_float(profile_row.get("bust"))
        db_waist = _to_positive_float(profile_row.get("waist"))
        db_hip = _to_positive_float(profile_row.get("hip"))
        db_body_shape = str(profile_row.get("body_shape") or "").strip()
        db_skin_tone = str(profile_row.get("skin_tone") or "").strip()
        raw_concerns = profile_row.get("body_concerns")
        db_body_concerns: list[str] = (
            [str(c).strip() for c in raw_concerns if str(c).strip()]
            if isinstance(raw_concerns, list)
            else ([raw_concerns.strip()] if isinstance(raw_concerns, str) and raw_concerns.strip() else [])
        )
        profile_usual_sizes, profile_size_tokens = _extract_profile_usual_sizes(
            profile_row.get("usual_sizes")
        )
        has_db_body = any(
            [
                db_height is not None,
                db_weight is not None,
                db_bust is not None,
                db_waist is not None,
                db_hip is not None,
                bool(db_body_shape),
                bool(db_skin_tone),
                bool(db_body_concerns),
                bool(profile_size_tokens),
            ]
        )

        # Also extract any body info shared in the current chat session / current message
        session_texts_for_body = [
            str(item.get("text") or "").strip()
            for item in (history or [])
            if item.get("role") == "user" and str(item.get("text") or "").strip()
        ]
        if (current_message or "").strip():
            session_texts_for_body.append(current_message.strip())
        session_body = extract_body_info_from_texts(session_texts_for_body)
        has_session_body = any(
            [
                session_body["height"] is not None,
                session_body["weight"] is not None,
                session_body["bust"] is not None,
                session_body["waist"] is not None,
                session_body["hip"] is not None,
                bool(session_body["body_shape"]),
                bool(session_body["skin_tone"]),
                bool(session_body["body_concerns"]),
            ]
        )

        # Session values override DB values if the customer specifies updated measurements in chat
        height = session_body["height"] if session_body["height"] is not None else db_height
        weight = session_body["weight"] if session_body["weight"] is not None else db_weight
        bust = session_body["bust"] if session_body["bust"] is not None else db_bust
        waist = session_body["waist"] if session_body["waist"] is not None else db_waist
        hip = session_body["hip"] if session_body["hip"] is not None else db_hip
        body_shape = session_body["body_shape"] or db_body_shape
        skin_tone = session_body["skin_tone"] or db_skin_tone
        body_concerns = list(dict.fromkeys([*db_body_concerns, *session_body["body_concerns"]]))
        has_body_profile = has_db_body or has_session_body
        if has_db_body and has_session_body:
            body_profile_source = "profile+session"
        elif has_db_body:
            body_profile_source = "profile"
        elif has_session_body:
            body_profile_source = "session"
        else:
            body_profile_source = "none"

        recommended_size = _estimate_selene_size(weight, bust, waist, hip)
        for sz_tok in profile_size_tokens:
            size_counts[sz_tok] += 3

        body_guidelines, body_rec_fits, body_rec_lengths, body_rec_colors = (
            _derive_body_styling_guidelines(height, weight, body_shape, skin_tone, body_concerns)
            if has_body_profile
            else ([], [], [], [])
        )
        for f in body_rec_fits:
            fit_scores[f] += 1.6
        for l in body_rec_lengths:
            length_scores[l] += 1.6
        for c in body_rec_colors:
            color_scores[c] += 1.5

        if gender or age_group or has_db_body:
            sources_used.append("profile")

        # 1. Search history (highest weight = 3.0 for recent intent)
        if search_rows:
            sources_used.append("search_history")
            for idx, row in enumerate(search_rows):
                search_weight = 3.0 if idx < 10 else 2.0
                kw = str(row.get("keyword") or "").strip()
                if kw:
                    self._score_text(
                        kw, search_weight, category_scores, style_scores, length_scores, fit_scores, color_scores
                    )
                    if _OCCASION_HINT_RE.search(kw):
                        has_occasion_signal = True
                    if _MATERIAL_HINT_RE.search(kw):
                        has_material_signal = True

                filters = row.get("filters_json") or {}
                if isinstance(filters, dict):
                    for cat in filters.get("categories") or []:
                        category_scores[str(cat).strip()] += search_weight
                    for col in filters.get("colors") or []:
                        color_scores[str(col).strip()] += search_weight
                    for sz in filters.get("sizes") or []:
                        size_counts[str(sz).strip()] += 1
                    min_p = filters.get("minPrice")
                    max_p = filters.get("maxPrice")
                    if min_p is not None and max_p is not None:
                        try:
                            prices.extend([float(min_p), float(max_p)])
                        except (TypeError, ValueError):
                            pass

        # 2. Wishlist (weight = 2.5)
        if wishlist_products or guest_wishlist_names:
            sources_used.append("wishlist")
            for prod in wishlist_products:
                cat_obj = prod.get("categories") or {}
                if isinstance(cat_obj, list):
                    cat_obj = cat_obj[0] if cat_obj else {}
                cat_name = str(cat_obj.get("name") or "").strip()
                if cat_name:
                    category_scores[cat_name] += 2.5
                combined = f"{prod.get('product_name') or ''} {prod.get('description') or ''}"
                self._score_text(
                    combined, 2.5, category_scores, style_scores, length_scores, fit_scores, color_scores
                )
                if _MATERIAL_HINT_RE.search(combined):
                    has_material_signal = True
                p = prod.get("discount_price") or prod.get("original_price")
                if p is not None:
                    try:
                        prices.append(float(p))
                    except (TypeError, ValueError):
                        pass
            for name in guest_wishlist_names:
                if not wishlist_products:
                    self._score_text(
                        name, 2.5, category_scores, style_scores, length_scores, fit_scores, color_scores
                    )

        # 3. Orders — deep purchase history analysis with time-decay (base weight = 1.8)
        purchased_product_ids: list[str] = []
        purchased_categories_scores: dict[str, float] = defaultdict(float)
        total_order_value = 0.0
        total_order_items = 0
        last_order_days_ago: int | None = None
        if orders:
            sources_used.append("orders")
            for order in orders:
                decay = _order_time_decay(order.get("created_at"))
                if last_order_days_ago is None and order.get("created_at"):
                    try:
                        dt = datetime.fromisoformat(str(order.get("created_at")).replace("Z", "+00:00"))
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=timezone.utc)
                        last_order_days_ago = max(int((datetime.now(timezone.utc) - dt).total_seconds() // 86400), 0)
                    except Exception:
                        pass
                order_weight = 1.8 * decay
                for item in order.get("order_items") or []:
                    qty = max(int(item.get("quantity") or 1), 1)
                    pid = str(item.get("product_id") or "").strip()
                    if pid and pid not in purchased_product_ids:
                        purchased_product_ids.append(pid)
                    name = str(item.get("product_name") or "").strip()
                    before_cats = dict(category_scores)
                    self._score_text(
                        name, order_weight, category_scores, style_scores, length_scores, fit_scores, color_scores
                    )
                    for cat_k, cat_v in category_scores.items():
                        diff = cat_v - before_cats.get(cat_k, 0.0)
                        if diff > 0:
                            purchased_categories_scores[cat_k] += diff
                    sz = str(item.get("size") or "").strip()
                    if sz:
                        size_counts[sz] += qty
                    col = str(item.get("color") or "").strip()
                    if col:
                        color_scores[col] += order_weight
                    unit_price = item.get("unit_price")
                    if unit_price is not None:
                        try:
                            p_val = float(unit_price)
                            prices.append(p_val)
                            total_order_value += p_val * qty
                        except (TypeError, ValueError):
                            pass
                    total_order_items += qty

        purchased_categories = _top_keys(purchased_categories_scores, limit=4, min_score=0.5)
        avg_order_value = round(total_order_value / max(len(orders), 1), 0) if orders else 0.0
        spending_tier = ""
        if avg_order_value > 0:
            if avg_order_value < 450000:
                spending_tier = "economy"
            elif avg_order_value <= 950000:
                spending_tier = "mid"
            else:
                spending_tier = "premium"
        purchase_stats: dict[str, Any] = (
            {
                "order_count": len(orders),
                "total_items": total_order_items,
                "avg_order_value": avg_order_value,
                "spending_tier": spending_tier,
                "last_order_days_ago": last_order_days_ago,
            }
            if orders
            else {}
        )

        # 4. Long-term AI memory (weight = 1.5)
        if memory_text:
            sources_used.append("memory")
            self._score_text(
                memory_text, 1.5, category_scores, style_scores, length_scores, fit_scores, color_scores
            )
            if _OCCASION_HINT_RE.search(memory_text):
                has_occasion_signal = True
            if _MATERIAL_HINT_RE.search(memory_text):
                has_material_signal = True

        # 5. Current-session user messages (weight = 2.5 so answers in Hướng 2 take effect immediately)
        session_user_texts = [
            str(item.get("text") or "").strip()
            for item in (history or [])
            if item.get("role") == "user" and str(item.get("text") or "").strip()
        ]
        if session_user_texts:
            session_combined = " ".join(session_user_texts)
            before_count = (
                len(category_scores)
                + len(style_scores)
                + len(length_scores)
                + len(fit_scores)
                + len(color_scores)
            )
            self._score_text(
                session_combined, 2.5, category_scores, style_scores, length_scores, fit_scores, color_scores
            )
            if _OCCASION_HINT_RE.search(session_combined):
                has_occasion_signal = True
            if _MATERIAL_HINT_RE.search(session_combined):
                has_material_signal = True
            after_count = (
                len(category_scores)
                + len(style_scores)
                + len(length_scores)
                + len(fit_scores)
                + len(color_scores)
            )
            if after_count > before_count or has_occasion_signal or has_material_signal:
                sources_used.append("session")

        # 6. Feedback-based Learning (explicit feedback + message reactions + implicit session signals)
        feedback_liked_ids: list[str] = feedback_summary.get("liked_product_ids") or []
        feedback_disliked_ids: list[str] = feedback_summary.get("disliked_product_ids") or []
        feedback_trait_weights: dict[str, float] = feedback_summary.get("trait_weights") or {}
        if feedback_liked_ids or feedback_disliked_ids or feedback_trait_weights:
            sources_used.append("feedback")
        for trait_key, trait_weight in feedback_trait_weights.items():
            if ":" not in trait_key:
                continue
            group, val = trait_key.split(":", 1)
            if group == "color":
                color_scores[val] += trait_weight
            elif group == "style":
                style_scores[val] += trait_weight
            elif group == "fit":
                fit_scores[val] += trait_weight
            elif group == "length":
                length_scores[val] += trait_weight
            elif group == "category":
                category_scores[val] += trait_weight

        context_signals = _extract_context_signals(current_message, history)
        if context_signals.get("occasion"):
            has_occasion_signal = True

        preferred_categories = _top_keys(category_scores, limit=3, min_score=1.5)
        preferred_styles = _top_keys(style_scores, limit=3, min_score=1.5)
        preferred_lengths = _top_keys(length_scores, limit=2, min_score=1.5)
        preferred_fits = _top_keys(fit_scores, limit=2, min_score=1.5)
        preferred_colors = _top_keys(color_scores, limit=3, min_score=1.5)
        usual_sizes = [
            sz for sz, _ in sorted(size_counts.items(), key=lambda kv: kv[1], reverse=True)[:3]
        ]

        price_range: dict[str, float] | None = None
        if prices:
            avg_price = sum(prices) / len(prices)
            price_range = {
                "min": round(max(0.0, avg_price * 0.65), -3),
                "max": round(avg_price * 1.4, -3),
            }

        # Avoided traits (explicit negative statements + negative feedback + dominant opposites)
        avoided_traits: dict[str, list[str]] = {
            k: list(v) for k, v in (feedback_summary.get("avoided_traits") or {}).items()
        }
        if memory_text:
            mem_neg = extract_negative_traits_from_texts([memory_text])
            for k, vals in mem_neg.items():
                bucket = avoided_traits.setdefault(k, [])
                for v in vals:
                    if v not in bucket:
                        bucket.append(v)

        if length_scores.get("ngan", 0.0) >= 3.0 and length_scores.get("dai", 0.0) == 0.0:
            avoided_traits.setdefault("lengths", [])
            if "dai" not in avoided_traits["lengths"]:
                avoided_traits["lengths"].append("dai")
        elif length_scores.get("dai", 0.0) >= 3.0 and length_scores.get("ngan", 0.0) == 0.0:
            avoided_traits.setdefault("lengths", [])
            if "ngan" not in avoided_traits["lengths"]:
                avoided_traits["lengths"].append("ngan")

        if fit_scores.get("om", 0.0) >= 3.0 and fit_scores.get("suong", 0.0) == 0.0 and fit_scores.get("xoe", 0.0) == 0.0:
            avoided_traits.setdefault("fits", [])
            for f in ("suong", "xoe"):
                if f not in avoided_traits["fits"]:
                    avoided_traits["fits"].append(f)
        elif (fit_scores.get("suong", 0.0) + fit_scores.get("xoe", 0.0)) >= 3.0 and fit_scores.get("om", 0.0) == 0.0:
            avoided_traits.setdefault("fits", [])
            if "om" not in avoided_traits["fits"]:
                avoided_traits["fits"].append("om")

        # Missing dimensions & confidence scoring
        missing_dimensions: list[str] = []
        if not has_occasion_signal and not preferred_styles:
            missing_dimensions.append("occasion")
        if not preferred_styles:
            missing_dimensions.append("style")
        if not preferred_lengths and not preferred_fits:
            missing_dimensions.append("fit_length")
        if not preferred_colors:
            missing_dimensions.append("color")
        if not has_material_signal:
            missing_dimensions.append("material")
        if not price_range:
            missing_dimensions.append("budget")

        populated_dims = sum(
            1
            for has_val in (
                preferred_categories,
                preferred_styles,
                preferred_lengths or preferred_fits,
                preferred_colors,
                price_range,
            )
            if has_val
        )
        max_signal = max(
            [0.0]
            + list(category_scores.values())
            + list(style_scores.values())
            + list(length_scores.values())
            + list(fit_scores.values())
        )

        if not sources_used and populated_dims == 0 and not has_body_profile:
            confidence_level = "empty"
        elif (populated_dims >= 3 and len(sources_used) >= 2) or (has_body_profile and populated_dims >= 2):
            confidence_level = "high"
        elif populated_dims >= 2 or max_signal >= 4.5 or has_body_profile:
            confidence_level = "medium"
        else:
            confidence_level = "low"

        body_parts: list[str] = []
        if height is not None:
            h_int = int(height) if float(height).is_integer() else height
            body_parts.append(f"Chiều cao: {h_int} cm")
        if weight is not None:
            w_int = int(weight) if float(weight).is_integer() else weight
            body_parts.append(f"Cân nặng: {w_int} kg")
        if bust is not None or waist is not None or hip is not None:
            meas_tokens = []
            if bust is not None:
                meas_tokens.append(f"ngực {int(bust) if float(bust).is_integer() else bust}cm")
            if waist is not None:
                meas_tokens.append(f"eo {int(waist) if float(waist).is_integer() else waist}cm")
            if hip is not None:
                meas_tokens.append(f"hông {int(hip) if float(hip).is_integer() else hip}cm")
            body_parts.append(f"Số đo 3 vòng: {', '.join(meas_tokens)}")
        if body_shape:
            body_parts.append(f"Dáng người: {body_shape}")
        if skin_tone:
            body_parts.append(f"Tông da: {skin_tone}")
        if body_concerns:
            body_parts.append(f"Điểm muốn che / lưu ý vóc dáng: {', '.join(body_concerns)}")
        if profile_usual_sizes:
            if isinstance(profile_usual_sizes, dict):
                sz_desc = ", ".join(f"{k}: {v}" for k, v in profile_usual_sizes.items())
            else:
                sz_desc = ", ".join(str(x) for x in profile_usual_sizes)
            body_parts.append(f"Size thường mặc trong hồ sơ: {sz_desc}")
        if recommended_size:
            body_parts.append(f"Size gợi ý theo bảng size Selene: {recommended_size}")
        if body_guidelines:
            body_parts.append(f"Nguyên tắc chọn đồ tôn dáng: {' '.join(body_guidelines)}")
        body_profile_summary = "; ".join(body_parts)

        summary_parts: list[str] = []
        if gender:
            summary_parts.append(f"Giới tính: {gender}")
        if age_group:
            summary_parts.append(f"Độ tuổi: {age_group}")
        if body_profile_summary:
            summary_parts.append(body_profile_summary)
        if preferred_categories:
            summary_parts.append(f"Danh mục quan tâm: {', '.join(preferred_categories)}")
        if preferred_styles:
            summary_parts.append(f"Phong cách: {', '.join(preferred_styles)}")
        if preferred_lengths:
            summary_parts.append(f"Độ dài ưa thích: {', '.join(preferred_lengths)}")
        if preferred_fits:
            summary_parts.append(f"Phom dáng ưa thích: {', '.join(preferred_fits)}")
        if preferred_colors:
            summary_parts.append(f"Màu sắc ưa thích: {', '.join(preferred_colors)}")
        if usual_sizes:
            summary_parts.append(f"Size thường chọn: {', '.join(usual_sizes)}")
        if price_range:
            summary_parts.append(
                f"Ngân sách tham khảo: {int(price_range['min']):,}đ - {int(price_range['max']):,}đ".replace(",", ".")
            )
        if avoided_traits:
            summary_parts.append(f"Nên hạn chế gợi ý (trừ khi khách hỏi rõ): {avoided_traits}")

        return UserPreferenceProfile(
            gender=gender,
            age_group=age_group,
            height=height,
            weight=weight,
            body_shape=body_shape,
            bust=bust,
            waist=waist,
            hip=hip,
            skin_tone=skin_tone,
            body_concerns=body_concerns,
            profile_usual_sizes=profile_usual_sizes,
            has_body_profile=has_body_profile,
            body_profile_source=body_profile_source,
            recommended_size=recommended_size,
            body_styling_guidelines=body_guidelines,
            body_profile_summary=body_profile_summary,
            preferred_categories=preferred_categories,
            preferred_styles=preferred_styles,
            preferred_lengths=preferred_lengths,
            preferred_fits=preferred_fits,
            preferred_colors=preferred_colors,
            price_range=price_range,
            usual_sizes=usual_sizes,
            avoided_traits=avoided_traits,
            purchased_product_ids=purchased_product_ids,
            purchased_categories=purchased_categories,
            purchase_stats=purchase_stats,
            feedback_liked_ids=feedback_liked_ids,
            feedback_disliked_ids=feedback_disliked_ids,
            feedback_trait_weights=feedback_trait_weights,
            context_signals=context_signals,
            confidence_level=confidence_level,
            missing_dimensions=missing_dimensions,
            signal_summary="; ".join(summary_parts),
            data_sources_used=sources_used,
        )

    def extract_preference_note(self, message: str) -> str:
        """Extract concise long-term preference note from a single user message for immediate memory update."""
        text = (message or "").strip()
        if not text:
            return ""
        cat_s: dict[str, float] = defaultdict(float)
        sty_s: dict[str, float] = defaultdict(float)
        len_s: dict[str, float] = defaultdict(float)
        fit_s: dict[str, float] = defaultdict(float)
        col_s: dict[str, float] = defaultdict(float)
        self._score_text(text, 2.0, cat_s, sty_s, len_s, fit_s, col_s)

        parts: list[str] = []
        if sty_s:
            parts.append(f"phong cách {', '.join(sty_s.keys())}")
        if len_s:
            parts.append(f"độ dài {', '.join(len_s.keys())}")
        if fit_s:
            parts.append(f"phom {', '.join(fit_s.keys())}")
        if col_s:
            parts.append(f"màu {', '.join(col_s.keys())}")
        occasion_matches = list(
            dict.fromkeys(m.group(0).strip().lower() for m in _OCCASION_HINT_RE.finditer(text))
        )
        if occasion_matches:
            parts.append(f"dịp mặc {', '.join(occasion_matches[:3])}")
        material_matches = list(
            dict.fromkeys(m.group(0).strip().lower() for m in _MATERIAL_HINT_RE.finditer(text))
        )
        if material_matches:
            parts.append(f"chất liệu {', '.join(material_matches[:3])}")

        neg_traits = extract_negative_traits_from_texts([text])
        if neg_traits:
            neg_desc = ", ".join(f"{k}: {'/'.join(v)}" for k, v in neg_traits.items())
            parts.append(f"tránh {neg_desc}")

        return "; ".join(parts)

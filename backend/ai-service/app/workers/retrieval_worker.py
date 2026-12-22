import asyncio
import base64
import json
import logging
import math
import re
from typing import Any
from urllib.parse import quote

import httpx
from supabase import Client, create_client

from app.clients.embedding_client import EmbeddingClient
from app.clients.llm_client import LLMClient
from app.clients.qdrant_client import QdrantStoreClient
from app.clients.reranker_client import RerankerClient
from app.core.config import settings
from app.schemas.context import PipelineContext, RetrievedItem, UserPreferenceProfile
from app.services.collaborative_service import CollaborativeService
from app.services.ranking_service import _hit_text_blob, _matches_explicit_color, dynamic_rerank
from app.workers.base import BaseWorker
from app.workers.rewrite_worker import (
    _split_reply_product_prefix,
    extract_explicit_substyle,
    extract_primary_category,
)

logger = logging.getLogger(__name__)


def _unwrap_first_image(val: Any) -> str | None:
    """Recursively extract the first valid URL string from list/dict/JSON-string."""
    if not val:
        return None
    if isinstance(val, list):
        for item in val:
            found = _unwrap_first_image(item)
            if found:
                return found
        return None
    if isinstance(val, dict):
        return _unwrap_first_image(val.get("url") or val.get("image_url") or val.get("src"))
    if isinstance(val, str):
        s = val.strip()
        if not s or s in ("[", "]", "null", "undefined"):
            return None
        if s.startswith("[") or s.startswith("{"):
            try:
                return _unwrap_first_image(json.loads(s))
            except json.JSONDecodeError:
                return None
        clean = s.strip("\"'").strip()
        return clean if len(clean) >= 5 else None
    return None


def _extract_first_image_url(payload: dict[str, Any]) -> str | None:
    """Return the first valid image URL from Qdrant payload variants."""
    for key in ("image_url", "image_urls", "images"):
        found = _unwrap_first_image(payload.get(key))
        if found:
            return found

    snapshot = payload.get("source_snapshot")
    if isinstance(snapshot, dict):
        return _unwrap_first_image(snapshot.get("image_urls"))
    return None


def _hit_dedup_key(hit: dict[str, Any]) -> str:
    payload = hit.get("payload") or {}
    return str(payload.get("product_id") or payload.get("id") or hit["id"])


def _matches_active_name(hit: dict[str, Any], active_names: list[str]) -> bool:
    if not active_names:
        return False
    payload = hit.get("payload") or {}
    product_name = str(
        payload.get("product_name") or payload.get("name") or payload.get("title") or ""
    ).casefold()
    product_id = str(payload.get("product_id") or payload.get("id") or "").casefold()
    if not product_name and not product_id:
        return False

    for target in active_names:
        needle = " ".join(target.split()).casefold()
        if not needle:
            continue
        if needle in product_name or needle == product_id:
            return True
        # Match by SKU/code token (e.g. Z04612) if full name differs slightly
        tokens = [tok for tok in needle.split() if len(tok) >= 4 and any(c.isdigit() for c in tok)]
        if any(tok in product_name or tok == product_id for tok in tokens):
            return True
    return False


_HIT_LONG_PANTS_RE = re.compile(
    r"(?<!\w)(?:quần\s*(?:dài|tây|âu|suông|ống\s*rộng|ống\s*suông|công\s*sở|jean\s*dài)|quần\s+suông)(?!\w)",
    re.IGNORECASE,
)
_HIT_SHORT_PANTS_RE = re.compile(
    r"(?<!\w)(?:quần\s*(?:short|sooc|đùi|ngắn|giả\s*váy)|short\s*(?:nữ|cạp\s*cao|ống\s*rộng|nỉ|jean|kaki|tweed|vải)|chân\s*váy\s*quần|skort)(?!\w)",
    re.IGNORECASE,
)
_HIT_SKIRT_RE = re.compile(r"(?<!\w)chân\s*váy(?!\s*quần)(?!\w)", re.IGNORECASE)

_CATEGORY_LABELS = {
    "set_bo": "Set bộ",
    "ao_khoac": "Áo khoác",
    "chan_vay": "Chân váy",
    "quan_ao_dai": "Áo dài",
    "quan_short": "Quần short",
    "quan_dai": "Quần",
    "dam": "Đầm / Váy",
    "ao": "Áo",
}

_SUBSTYLE_LABELS = {
    "quan_short": "quần ngắn / quần short",
    "quan_dai": "quần dài",
    "chan_vay": "chân váy",
}

_extract_explicit_substyle = extract_explicit_substyle


def _hit_text_blob(hit: dict[str, Any]) -> str:
    payload = hit.get("payload") or {}
    return " ".join(
        str(payload.get(k) or "")
        for k in ("product_name", "name", "title", "description", "text", "content")
    )


def _infer_substyle_from_payload(payload: dict[str, Any], target_category: str) -> str:
    """Infer bottom substyle ('quan_short', 'quan_dai', 'chan_vay') from a product payload."""
    if target_category == "quan_short":
        return "quan_short"
    blob = " ".join(
        str(payload.get(k) or "")
        for k in ("product_name", "name", "title", "description", "text", "content")
    )
    has_short = bool(_HIT_SHORT_PANTS_RE.search(blob))
    has_long = bool(_HIT_LONG_PANTS_RE.search(blob))
    has_skirt = bool(_HIT_SKIRT_RE.search(blob))
    payload_len = str(payload.get("length") or "").strip().lower()

    if target_category == "quan_dai":
        if has_short and not has_long:
            return "quan_short"
        if has_long or payload_len == "dai":
            return "quan_dai"
        return ""
    if target_category == "set_bo":
        if has_short and not has_long:
            return "quan_short"
        if has_long and not has_short:
            return "quan_dai"
        if has_skirt and not has_long and not has_short:
            return "chan_vay"
        if payload_len == "ngan" and not has_long and not has_skirt:
            return "quan_short"
        if payload_len == "dai" and not has_short and not has_skirt:
            return "quan_dai"
    return ""


def _matches_substyle(hit: dict[str, Any], target_category: str, substyle: str) -> bool:
    """Check whether a Qdrant hit matches an explicit substyle (e.g. long pants vs shorts inside a set or pants)."""
    if not substyle:
        return True
    payload = hit.get("payload") or {}
    blob = _hit_text_blob(hit)
    has_short = bool(_HIT_SHORT_PANTS_RE.search(blob))
    has_long = bool(_HIT_LONG_PANTS_RE.search(blob))
    has_skirt = bool(_HIT_SKIRT_RE.search(blob))
    payload_len = str(payload.get("length") or "").strip().lower()

    if target_category == "quan_dai":
        if substyle == "quan_dai":
            return not has_short
        if substyle == "quan_short":
            return has_short or (payload_len == "ngan" and not has_long)
        return True
    if target_category == "set_bo":
        if substyle == "quan_dai":
            return (has_long or (payload_len == "dai" and not has_skirt)) and not has_short
        if substyle == "quan_short":
            return (has_short or (payload_len == "ngan" and not has_skirt)) and not has_long
        if substyle == "chan_vay":
            return has_skirt and not has_long and not has_short
    return True


_SLEEVE_LENGTH_RE = re.compile(
    r"(?:ngắn|dài|lỡ)\s+tay|tay\s+(?:ngắn|dài|lỡ|bồng|phồng)",
    re.IGNORECASE,
)
_LENGTH_SHORT_DESC_RE = re.compile(
    r"(?<!\w)(?:độ\s*dài\s*trên\s*gối|trên\s*gối|dáng\s*ngắn|\bmini\b|quần\s*(?:short|sooc|đùi|ngắn)|chân\s*váy\s*ngắn|váy\s*ngắn|croptop|crop\s*top|\bngắn\b)(?!\w)",
    re.IGNORECASE,
)
_LENGTH_MIDI_DESC_RE = re.compile(
    r"(?<!\w)(?:\bmidi\b|ngang\s*gối|qua\s*gối|dáng\s*lửng|quần\s*lửng)(?!\w)",
    re.IGNORECASE,
)
_LENGTH_LONG_DESC_RE = re.compile(
    r"(?<!\w)(?:dáng\s*dài|quần\s*(?:dài|ống\s*suông|ống\s*rộng|tây|âu)|chân\s*váy\s*dài|váy\s*dài|\bmaxi\b|chấm\s*gót|mắt\s*cá|\bdài\b)(?!\w)",
    re.IGNORECASE,
)

_SILHOUETTE_RULES: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(r"chữ\s*a\b", re.IGNORECASE), "chu_a", "chữ A"),
    (re.compile(r"xếp\s*ly|dập\s*ly", re.IGNORECASE), "xep_ly", "xếp ly"),
    (re.compile(r"bút\s*chì", re.IGNORECASE), "but_chi", "bút chì"),
    (re.compile(r"đuôi\s*cá", re.IGNORECASE), "duoi_ca", "đuôi cá"),
    (re.compile(r"\bxòe\b|dáng\s*xòe", re.IGNORECASE), "xoe", "xòe"),
    (re.compile(r"\bôm\b|bodycon|chiết\s*eo", re.IGNORECASE), "om", "ôm"),
    (re.compile(r"suông|form\s*rộng|phom\s*rộng|oversize", re.IGNORECASE), "suong", "suông rộng"),
    (re.compile(r"ống\s*rộng|ống\s*suông", re.IGNORECASE), "ong_rong", "ống rộng"),
    (re.compile(r"cạp\s*cao|lưng\s*cao", re.IGNORECASE), "cap_cao", "cạp cao"),
    (re.compile(r"bo\s*gấu", re.IGNORECASE), "bo_gau", "bo gấu"),
    (re.compile(r"kéo\s*kh[oó][aá]|kh[oó][aá]\s*kéo|\bzip\b", re.IGNORECASE), "keo_khoa", "kéo khóa"),
    (re.compile(r"cài\s*cúc|đính\s*cúc|hàng\s*cúc|cài\s*khuy", re.IGNORECASE), "cai_cuc", "cài cúc"),
    (re.compile(r"croptop|crop\s*top", re.IGNORECASE), "croptop", "croptop"),
    (re.compile(r"\bpeplum\b", re.IGNORECASE), "peplum", "peplum"),
    (re.compile(r"cổ\s*đức|cổ\s*sơ\s*mi|cổ\s*bẻ", re.IGNORECASE), "co_duc", "cổ đức"),
    (re.compile(r"cổ\s*tròn", re.IGNORECASE), "co_tron", "cổ tròn"),
    (re.compile(r"cổ\s*v\b|cổ\s*tim", re.IGNORECASE), "co_v", "cổ V"),
    (re.compile(r"cổ\s*vuông", re.IGNORECASE), "co_vuong", "cổ vuông"),
    (re.compile(r"hai\s*dây", re.IGNORECASE), "hai_day", "hai dây"),
    (re.compile(r"trễ\s*vai", re.IGNORECASE), "tre_vai", "trễ vai"),
    (re.compile(r"sát\s*nách|không\s*tay", re.IGNORECASE), "sat_nach", "sát nách"),
]

_MATERIAL_DESC_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bnỉ\b", re.IGNORECASE), "nỉ"),
    (re.compile(r"\btweed\b", re.IGNORECASE), "tweed"),
    (re.compile(r"\blụa\b", re.IGNORECASE), "lụa"),
    (re.compile(r"\bvoan\b", re.IGNORECASE), "voan"),
    (re.compile(r"\bren\b", re.IGNORECASE), "ren"),
    (re.compile(r"\bdenim\b|\bjean", re.IGNORECASE), "denim"),
    (re.compile(r"\bkaki\b", re.IGNORECASE), "kaki"),
    (re.compile(r"\bcotton\b", re.IGNORECASE), "cotton"),
    (re.compile(r"\blinen\b", re.IGNORECASE), "linen"),
    (re.compile(r"\bthô\b", re.IGNORECASE), "thô"),
    (re.compile(r"\bvải\s*dạ\b|\bdạ\b", re.IGNORECASE), "dạ"),
    (re.compile(r"\blen\b", re.IGNORECASE), "len"),
    (re.compile(r"\btơ\b", re.IGNORECASE), "tơ"),
    (re.compile(r"\bkate\b", re.IGNORECASE), "kate"),
    (re.compile(r"tuyết\s*mưa", re.IGNORECASE), "tuyết mưa"),
    (re.compile(r"\bgấm\b", re.IGNORECASE), "gấm"),
    (re.compile(r"\bnhung\b", re.IGNORECASE), "nhung"),
]

_STYLE_DESC_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"trẻ\s*trung|năng\s*động|thể\s*thao|dạo\s*phố", re.IGNORECASE), "nang_dong"),
    (re.compile(r"thanh\s*lịch|công\s*sở|văn\s*phòng", re.IGNORECASE), "cong_so"),
    (re.compile(r"nữ\s*tính|dịu\s*dàng|ngọt\s*ngào", re.IGNORECASE), "nu_tinh"),
    (re.compile(r"sang\s*trọng|dự\s*tiệc|quyến\s*rũ", re.IGNORECASE), "du_tiec"),
    (re.compile(r"tối\s*giản|ứng\s*dụng\s*cao|thoải\s*mái", re.IGNORECASE), "toi_gian"),
]

_DESIGN_SECTION_RE = re.compile(
    r"kiểu\s*dáng\s*[:：]\s*(.+?)(?=(?:sản\s*phẩm\s*thuộc\s*dòng|dòng\s*sản\s*phẩm|chất\s*liệu|màu\s*sắc|lưu\s*ý|hướng\s*dẫn)\s*[:：]|$)",
    re.IGNORECASE | re.DOTALL,
)
_PRODUCT_LINE_RE = re.compile(
    r"(?:sản\s*phẩm\s*thuộc\s*dòng\s*sản\s*phẩm|dòng\s*sản\s*phẩm)\s*[:：]\s*([^\n.;,]{2,60})",
    re.IGNORECASE,
)


def _extract_description_attributes(
    name: str,
    description: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Parse structured garment attributes from product name and description (especially Kiểu dáng & Dòng sản phẩm)."""
    payload = payload or {}
    clean_desc = " ".join((description or "").split())
    combined = f"{name or ''} {clean_desc}".strip()

    design_excerpt = ""
    design_match = _DESIGN_SECTION_RE.search(description or "")
    if design_match:
        design_excerpt = " ".join(design_match.group(1).split()).strip(" .:-")
    elif clean_desc:
        design_excerpt = clean_desc
    if len(design_excerpt) > 220:
        design_excerpt = design_excerpt[:220].rsplit(" ", 1)[0].strip()

    product_line = ""
    line_match = _PRODUCT_LINE_RE.search(description or "")
    if line_match:
        product_line = " ".join(line_match.group(1).split()).strip(" .:-")

    length_text = _SLEEVE_LENGTH_RE.sub(" ", combined)
    garment_length = ""
    if _LENGTH_SHORT_DESC_RE.search(length_text):
        garment_length = "ngan"
    elif _LENGTH_MIDI_DESC_RE.search(length_text):
        garment_length = "midi"
    elif _LENGTH_LONG_DESC_RE.search(length_text):
        garment_length = "dai"
    if not garment_length:
        garment_length = str(payload.get("length") or "").strip().lower()

    silhouettes: list[str] = []
    silhouette_labels: list[str] = []
    for pat, key, label in _SILHOUETTE_RULES:
        if pat.search(combined):
            silhouettes.append(key)
            silhouette_labels.append(label)

    materials = list(dict.fromkeys(
        [str(m).strip().lower() for m in (payload.get("materials") or []) if m]
        + [label for pat, label in _MATERIAL_DESC_RULES if pat.search(combined)]
    ))
    styles = list(dict.fromkeys(
        [str(s).strip().lower() for s in (payload.get("styles") or []) if s]
        + [key for pat, key in _STYLE_DESC_RULES if pat.search(combined)]
    ))

    return {
        "design_excerpt": design_excerpt,
        "product_line": product_line,
        "garment_length": garment_length,
        "silhouettes": silhouettes,
        "silhouette_labels": silhouette_labels,
        "materials": materials,
        "styles": styles,
    }


def _substyle_fallback_query(
    active_category: str,
    active_category_label: str,
    substyle: str,
    *,
    length: str = "",
) -> str:
    if active_category == "set_bo":
        if substyle == "quan_dai":
            return "Set bộ thiết kế áo và quần dài ống suông"
        if substyle == "quan_short":
            return "Set bộ thiết kế áo và quần short ngắn"
        if substyle == "chan_vay":
            if length == "ngan":
                return "Set bộ thiết kế áo và chân váy chữ A ngắn trên gối"
            if length == "dai":
                return "Set bộ thiết kế áo và chân váy dáng dài"
            return "Set bộ thiết kế áo và chân váy"
    if active_category == "quan_dai" and substyle == "quan_dai":
        return "Quần dài ống suông cạp cao nữ thiết kế"
    if active_category_label:
        return f"{active_category_label} nữ thiết kế thanh lịch"
    return ""


def _build_reference_search_queries(profile: dict[str, Any]) -> list[str]:
    """Build focused Vietnamese retrieval queries from a reference product's description & structured profile."""
    queries: list[str] = []
    if profile.get("search_query"):
        queries.append(str(profile["search_query"]).strip())

    cat_label = str(profile.get("category_label") or "").strip()
    substyle = str(profile.get("substyle") or "").strip()
    length = str(profile.get("length") or "").strip().lower()
    top_type = str(profile.get("top_type") or "").strip()
    material = str(profile.get("material") or "").strip()
    if not material:
        mats = profile.get("materials") or []
        material = str(mats[0]).strip() if mats else ""
    sil_labels = [str(s).strip() for s in (profile.get("silhouette_labels") or []) if s][:3]
    style = str(profile.get("style") or "").strip()

    length_phrase = {
        "ngan": "ngắn trên gối",
        "midi": "midi qua gối",
        "dai": "dáng dài",
    }.get(length, "")

    parts: list[str] = []
    if cat_label:
        parts.append(cat_label)
    if material:
        parts.append(material)
    if top_type:
        parts.append(top_type)
    if substyle in _SUBSTYLE_LABELS:
        parts.append(_SUBSTYLE_LABELS[substyle])
    if length_phrase and (substyle != "quan_short" or "ngắn" not in " ".join(parts).lower()):
        parts.append(length_phrase)
    parts.extend(sil_labels)
    if style:
        parts.append(style)
    structured_q = " ".join(p for p in parts if p).strip()
    if structured_q:
        queries.append(structured_q)

    design_excerpt = str(profile.get("design_excerpt") or "").strip()
    if design_excerpt and len(design_excerpt) >= 20:
        # Remove color-specific sentence when building design-driven query so we find same silhouette across colors
        design_q = re.sub(
            r"(?:set\s*đồ|sản\s*phẩm)?\s*sử\s*dụng\s*tone\s*màu[^.,;!?]*[.,;!?]?",
            " ",
            design_excerpt,
            flags=re.IGNORECASE,
        )
        design_q = " ".join(design_q.split()).strip(" .,-")
        if design_q:
            if cat_label and cat_label.casefold() not in design_q.casefold():
                design_q = f"{cat_label} {design_q}"
            queries.append(design_q[:180].strip())

    deduped: list[str] = []
    seen: set[str] = set()
    for q in queries:
        k = q.casefold()
        if q and k not in seen:
            seen.add(k)
            deduped.append(q)
    return deduped[:3]


def _rerank_by_reference_profile(
    hits: list[dict[str, Any]],
    ref_profile: dict[str, Any],
) -> list[dict[str, Any]]:
    """Boost candidates whose description/attributes closely match the reference garment's length, silhouette, material, and line."""
    if not hits or not ref_profile:
        return hits

    ref_length = str(ref_profile.get("length") or "").strip().lower()
    ref_silhouettes = set(ref_profile.get("silhouettes") or [])
    ref_materials = {str(m).strip().lower() for m in (ref_profile.get("materials") or []) if m}
    if ref_profile.get("material"):
        ref_materials.add(str(ref_profile["material"]).strip().lower())
    ref_styles = {str(s).strip().lower() for s in (ref_profile.get("styles") or []) if s}
    ref_line = str(ref_profile.get("product_line") or "").strip().casefold()

    scored: list[tuple[float, int, dict[str, Any]]] = []
    for idx, hit in enumerate(hits):
        payload = hit.get("payload") or {}
        cand_name = str(payload.get("product_name") or payload.get("name") or "")
        cand_desc = str(payload.get("description") or payload.get("text") or "")
        cand_attrs = _extract_description_attributes(cand_name, cand_desc, payload)

        bonus = 0.0
        cand_length = cand_attrs["garment_length"]
        if ref_length and cand_length:
            if cand_length == ref_length:
                bonus += 0.18
            elif (ref_length == "ngan" and cand_length in ("dai", "midi")) or (
                ref_length == "dai" and cand_length == "ngan"
            ):
                bonus -= 0.14

        if ref_silhouettes and cand_attrs["silhouettes"]:
            shared_sil = ref_silhouettes & set(cand_attrs["silhouettes"])
            bonus += min(0.20, 0.06 * len(shared_sil))

        if ref_materials and cand_attrs["materials"]:
            if ref_materials & set(cand_attrs["materials"]):
                bonus += 0.10

        if ref_line and cand_attrs["product_line"]:
            if cand_attrs["product_line"].casefold() == ref_line:
                bonus += 0.08

        if ref_styles and cand_attrs["styles"]:
            shared_styles = ref_styles & set(cand_attrs["styles"])
            bonus += min(0.10, 0.04 * len(shared_styles))

        base_score = float(hit.get("score", 0.0))
        scored.append((base_score + bonus, -idx, hit))

    scored.sort(key=lambda entry: (entry[0], entry[1]), reverse=True)
    return [entry[2] for entry in scored]


def _parse_json_object(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip())
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return {}
    try:
        parsed = json.loads(cleaned[start : end + 1])
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


def _matches_category(
    hit: dict[str, Any],
    target_category: str,
    *,
    strict_quan_dai: bool = False,
) -> bool:
    """Check whether a Qdrant hit belongs to the target canonical category key."""
    if not target_category:
        return True
    payload = hit.get("payload") or {}
    allowed = (
        {"quan_dai", "quan_short"}
        if target_category == "quan_dai" and not strict_quan_dai
        else {target_category}
    )

    product_name = str(
        payload.get("product_name") or payload.get("name") or payload.get("title") or ""
    )
    cat_name = str(payload.get("category_name") or payload.get("category") or "")
    name_key, _ = extract_primary_category(product_name)
    if name_key:
        return name_key in allowed
    cat_key, _ = extract_primary_category(cat_name)
    if cat_key:
        return cat_key in allowed

    product_type = str(payload.get("product_type") or "").strip().lower()
    if product_type and product_type != "khac":
        return product_type in allowed
    return False


def _matches_price_filter(hit: dict[str, Any], price_filter: dict[str, float] | None) -> bool:
    """Check whether a Qdrant hit falls within the requested min/max VND price filter."""
    if not price_filter:
        return True
    payload = hit.get("payload") or {}
    raw_price = payload.get("discount_price") or payload.get("price") or payload.get("original_price")
    if raw_price is None:
        return False
    try:
        price_val = float(raw_price)
    except (TypeError, ValueError):
        return False
    min_price = price_filter.get("min")
    max_price = price_filter.get("max")
    if min_price is not None and price_val < min_price:
        return False
    if max_price is not None and price_val > max_price:
        return False
    return True


def _rrf_merge(
    ranked_lists: list[list[dict[str, Any]]],
    top_k: int,
    rrf_k: int = 60,
) -> list[dict[str, Any]]:
    """Merge multiple Qdrant ranked result lists using Reciprocal Rank Fusion."""
    merged: dict[str, dict[str, Any]] = {}

    for hits in ranked_lists:
        for rank, hit in enumerate(hits, start=1):
            payload = hit.get("payload") or {}
            dedup_key = str(payload.get("product_id") or payload.get("id") or hit["id"])
            rrf_delta = 1.0 / (rrf_k + rank)
            raw_score = float(hit.get("score", 0.0))

            if dedup_key not in merged:
                merged[dedup_key] = {
                    "hit": hit,
                    "rrf_score": rrf_delta,
                    "max_score": raw_score,
                }
            else:
                merged[dedup_key]["rrf_score"] += rrf_delta
                if raw_score > merged[dedup_key]["max_score"]:
                    merged[dedup_key]["max_score"] = raw_score
                    merged[dedup_key]["hit"] = hit

    sorted_entries = sorted(
        merged.values(),
        key=lambda entry: (entry["rrf_score"], entry["max_score"]),
        reverse=True,
    )

    results: list[dict[str, Any]] = []
    for entry in sorted_entries[:top_k]:
        hit = dict(entry["hit"])
        hit["score"] = entry["max_score"]
        results.append(hit)
    return results


def _hit_matches_colors(hit: dict[str, Any], explicit_colors: set[str]) -> bool:
    """Return True if a Qdrant hit matches any requested color in payload colors or text."""
    if not explicit_colors:
        return True
    payload = hit.get("payload") or {}
    item_colors = {str(c).strip().casefold() for c in (payload.get("colors") or []) if c}
    blob_cf = _hit_text_blob(hit).casefold()
    return _matches_explicit_color(item_colors, blob_cf, explicit_colors)


def _item_matches_colors(item: RetrievedItem, explicit_colors: set[str]) -> bool:
    """Return True if an enriched RetrievedItem matches any requested color."""
    if not explicit_colors:
        return True
    payload = item.payload or {}
    item_colors = {str(c).strip().casefold() for c in (payload.get("colors") or []) if c}
    blob_cf = " ".join(
        str(part or "")
        for part in (
            item.product_name,
            item.description,
            item.text,
            item.category_name,
            payload.get("product_name"),
            payload.get("description"),
            payload.get("text"),
        )
    ).casefold()
    return _matches_explicit_color(item_colors, blob_cf, explicit_colors)


def _personalize_rerank(
    hits: list[dict[str, Any]],
    prefs: UserPreferenceProfile,
    explicit_override_traits: dict[str, list[str]],
    conversation_intent: str,
    active_category: str = "",
    cf_scores: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """Delegate to dynamic multi-signal ranking engine."""
    return dynamic_rerank(
        hits=hits,
        prefs=prefs,
        explicit_override_traits=explicit_override_traits,
        conversation_intent=conversation_intent,
        active_category=active_category,
        cf_scores=cf_scores,
        context_signals=prefs.context_signals,
    )


def _summarize_inventory(row: dict[str, Any]) -> dict[str, Any]:
    """Compute live stock summary from a Supabase or product-service product row."""
    product_status = str(row.get("status") or "").strip().lower()
    product_active = product_status == "active"

    category = row.get("categories")
    if isinstance(category, list):
        category = category[0] if category else {}
    if isinstance(category, dict) and category.get("status") is not None:
        category_active = str(category.get("status") or "").strip().lower() == "active"
    else:
        category_active = True

    is_active = product_active and category_active
    raw_variants = row.get("product_variants")
    if raw_variants is None:
        raw_variants = row.get("variants") or []

    available_variants: list[dict[str, Any]] = []
    all_sizes: set[str] = set()
    all_colors: set[str] = set()
    in_stock_sizes: set[str] = set()
    in_stock_colors: set[str] = set()
    total_stock = 0

    for variant in raw_variants:
        if not isinstance(variant, dict):
            continue
        size = str(variant.get("size") or "").strip()
        color = str(variant.get("color") or "").strip()
        if size:
            all_sizes.add(size)
        if color:
            all_colors.add(color)

        v_status = str(variant.get("status") or "").strip().lower()
        try:
            qty_float = float(variant.get("stock_quantity") or 0)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(qty_float):
            continue
        qty = int(qty_float)

        if is_active and v_status == "active" and qty > 0:
            total_stock += qty
            if size:
                in_stock_sizes.add(size)
            if color:
                in_stock_colors.add(color)
            available_variants.append(
                {
                    "size": size,
                    "color": color,
                    "stock_quantity": qty,
                }
            )

    available_variants.sort(key=lambda v: (v["color"], v["size"]))
    return {
        "stock_verified": True,
        "is_active": is_active,
        "in_stock": is_active and total_stock > 0,
        "total_stock": total_stock,
        "available_variants": available_variants,
        "sizes": sorted(in_stock_sizes),
        "colors": sorted(in_stock_colors),
        "out_of_stock_sizes": sorted(all_sizes - in_stock_sizes),
        "out_of_stock_colors": sorted(all_colors - in_stock_colors),
    }


def _build_retrieved_item(hit: dict[str, Any]) -> RetrievedItem:
    payload = dict(hit.get("payload") or {})
    return RetrievedItem(
        id=str(hit["id"]),
        score=round(float(hit.get("score", 0.0)), 4),
        product_id=str(payload.get("product_id") or payload.get("id") or "") or None,
        product_name=payload.get("product_name") or payload.get("name") or payload.get("title"),
        category_name=payload.get("category_name") or payload.get("category"),
        original_price=payload.get("original_price"),
        discount_price=payload.get("discount_price") or payload.get("price"),
        image_url=_extract_first_image_url(payload),
        description=payload.get("description"),
        text=payload.get("text") or payload.get("content"),
        payload=payload,
    )


def _build_rerank_query(context: PipelineContext, user_text_body: str) -> str:
    """Build a concise semantic query combining active category, must-have constraints, and user intent."""
    parts: list[str] = []
    seen_cf: set[str] = set()

    def _add(part: str) -> None:
        cleaned = " ".join((part or "").split()).strip()
        if not cleaned:
            return
        cf = cleaned.casefold()
        if any(cf in s or s in cf for s in seen_cf):
            return
        seen_cf.add(cf)
        parts.append(cleaned)

    if context.must_have_constraints:
        for constraint in context.must_have_constraints:
            _add(constraint)
    if context.active_category_label:
        _add(context.active_category_label)
    if context.rewritten_query:
        _add(context.rewritten_query)
    if user_text_body:
        _add(user_text_body)
    return " | ".join(parts)


def _format_hit_for_rerank(hit: dict[str, Any]) -> str:
    """Render a candidate product's name, category, materials, colors, and description for cross-encoder reranking."""
    payload = hit.get("payload") or {}
    name = str(payload.get("product_name") or payload.get("name") or payload.get("title") or "").strip()
    cat = str(payload.get("category_name") or payload.get("category") or "").strip()
    materials = [str(m).strip() for m in (payload.get("materials") or []) if m]
    colors = [str(c).strip() for c in (payload.get("colors") or []) if c]
    desc = str(payload.get("description") or payload.get("text") or payload.get("content") or "").strip()
    lines = []
    if name:
        lines.append(f"Tên sản phẩm: {name}")
    if cat:
        lines.append(f"Danh mục: {cat}")
    if materials:
        lines.append(f"Chất liệu: {', '.join(materials)}")
    if colors:
        lines.append(f"Màu sắc: {', '.join(colors)}")
    if desc:
        lines.append(f"Mô tả: {desc[:900]}")
    return "\n".join(lines)


def _normalize_size_token(size: str) -> str:
    cleaned = " ".join((size or "").strip().casefold().split())
    cleaned = re.sub(r"^(?:size|sz)\s*", "", cleaned)
    return cleaned.strip()


def _prioritize_recommended_size(
    items: list[RetrievedItem],
    prefs: UserPreferenceProfile,
) -> list[RetrievedItem]:
    """Soft-prioritize verified in-stock items that carry the customer's recommended/usual size (or free size)."""
    if len(items) <= 1:
        return items
    raw_targets = ([prefs.recommended_size] if prefs.recommended_size else []) + list(prefs.usual_sizes or [])
    target_tokens = {_normalize_size_token(s) for s in raw_targets if s and _normalize_size_token(s)}
    if not target_tokens:
        return items

    matching: list[RetrievedItem] = []
    others: list[RetrievedItem] = []
    for item in items:
        payload = item.payload or {}
        if not payload.get("stock_verified"):
            matching.append(item)
            continue
        in_stock_sizes = {
            _normalize_size_token(str(s))
            for s in (payload.get("sizes") or [])
            if str(s).strip()
        }
        is_free = any(tok in ("free", "freesize", "free size", "fs") for tok in in_stock_sizes)
        if is_free or bool(in_stock_sizes & target_tokens):
            matching.append(item)
        else:
            others.append(item)
    return matching + others


class RetrievalWorker(BaseWorker):
    """Embeds expanded queries in parallel, searches Qdrant, verifies live stock, and merges via RRF."""

    def __init__(
        self,
        embedding_client: EmbeddingClient,
        qdrant_client: QdrantStoreClient,
        collaborative_service: CollaborativeService | None = None,
        llm_client: LLMClient | None = None,
        reranker_client: RerankerClient | None = None,
    ) -> None:
        self.embedding_client = embedding_client
        self.qdrant_client = qdrant_client
        self.collaborative_service = collaborative_service or CollaborativeService()
        self.llm_client = llm_client
        self.reranker_client = reranker_client
        self._garment_profile_cache: dict[str, dict[str, Any]] = {}
        prod_url = settings.product_supabase_url.strip()
        prod_key = (
            settings.product_supabase_service_role_key.strip()
            or settings.product_supabase_key.strip()
        )
        self._product_supabase: Client | None = (
            create_client(prod_url, prod_key) if prod_url and prod_key else None
        )

    async def _analyze_garment_image(
        self,
        *,
        image_url: str,
        product_name: str,
        description: str,
        category: str,
    ) -> dict[str, Any]:
        """Inspect a product's image with multimodal LLM to extract garment structure (e.g. short vs long pants)."""
        if not image_url or not self.llm_client or not self.llm_client.is_configured():
            return {}
        try:
            async with httpx.AsyncClient(timeout=3.5, follow_redirects=True) as client:
                resp = await client.get(image_url)
                if resp.status_code != 200:
                    return {}
                content_type = (resp.headers.get("content-type") or "image/jpeg").split(";")[0].strip().lower()
                if not content_type.startswith("image/"):
                    return {}
                raw_bytes = resp.content
                if not raw_bytes or len(raw_bytes) > 3 * 1024 * 1024:
                    return {}
            b64_data = base64.b64encode(raw_bytes).decode("ascii")
            prompt = (
                f"Sản phẩm tham chiếu: {product_name}\n"
                f"Danh mục: {category or 'chưa rõ'}\n"
                f"Mô tả hiện có: {description[:300] if description else 'không có'}\n"
                "Hãy quan sát kỹ hình ảnh trang phục này và trả về đúng 1 JSON object (không markdown) với các khóa:\n"
                '{"bottom_type": "quan_short"|"quan_dai"|"chan_vay"|"none", '
                '"top_type": "mô tả ngắn kiểu áo/phần thân trên", '
                '"length": "ngan"|"midi"|"dai"|"", '
                '"fit": "om"|"suong"|"xoe"|"", '
                '"material": "chất liệu nhìn thấy như nỉ/lụa/voan/tweed/denim/cotton...", '
                '"style": "phong cách ngắn gọn", '
                '"summary": "tóm tắt 1 câu cực ngắn về cấu tạo bộ đồ (ví dụ: set bộ nỉ trắng gồm áo dài tay form rộng và quần short ngắn)", '
                '"search_query": "cụm từ tìm kiếm ngắn bằng tiếng Việt để tìm các mẫu tương đương đúng loại quần ngắn/dài/chân váy"}\n'
                "LƯU Ý QUAN TRỌNG: Nếu là set bộ, nhìn thật kỹ phần dưới là QUẦN NGẮN/QUẦN SHORT (hở chân trên gối -> bottom_type='quan_short'), "
                "QUẦN DÀI (che hết chân -> bottom_type='quan_dai'), hay CHÂN VÁY (bottom_type='chan_vay')."
            )
            raw = await asyncio.wait_for(
                self.llm_client.generate(
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.0,
                    max_tokens=240,
                    images=[{"data": b64_data, "mime_type": content_type}],
                ),
                timeout=5.0,
            )
            return _parse_json_object(raw)
        except Exception as exc:
            logger.debug("Reference garment image analysis skipped for %s: %r", product_name, exc)
            return {}

    async def _resolve_reference_product(
        self,
        context: PipelineContext,
    ) -> tuple[dict[str, Any], list[float] | None]:
        """Load the referenced shop product and extract a structured garment profile + vector."""
        anchor_pid = str(context.anchor_product_id or "").strip()
        ref_name = str(context.reference_product_name or "").strip()
        if not anchor_pid and not ref_name:
            return {}, None

        point: dict[str, Any] | None = None
        if anchor_pid and hasattr(self.qdrant_client, "get_by_product_id"):
            try:
                point = await asyncio.wait_for(
                    asyncio.to_thread(
                        self.qdrant_client.get_by_product_id,
                        anchor_pid,
                        with_vector=True,
                    ),
                    timeout=3.0,
                )
            except Exception as exc:
                logger.debug("Qdrant get_by_product_id failed for %s: %r", anchor_pid, exc)

        if point is None and ref_name:
            try:
                vecs = await asyncio.wait_for(
                    self.embedding_client.embed_batch([ref_name], task="retrieval.query"),
                    timeout=min(settings.embedding_timeout, 5.0),
                )
                if vecs:
                    hits = await asyncio.to_thread(
                        self.qdrant_client.search,
                        query_vector=vecs[0],
                        limit=5,
                    )
                    matched_hit = next(
                        (h for h in hits if _matches_active_name(h, [ref_name])),
                        None,
                    )
                    if matched_hit:
                        matched_pid = str(
                            (matched_hit.get("payload") or {}).get("product_id") or ""
                        ).strip()
                        if matched_pid and hasattr(self.qdrant_client, "get_by_product_id"):
                            full_pt = await asyncio.to_thread(
                                self.qdrant_client.get_by_product_id,
                                matched_pid,
                                with_vector=True,
                            )
                            point = full_pt or matched_hit
                        else:
                            point = matched_hit
            except Exception as exc:
                logger.debug("Reference product lookup by name failed for %s: %r", ref_name, exc)

        payload = dict((point or {}).get("payload") or {})
        ref_vector = (point or {}).get("vector")
        pid = str(payload.get("product_id") or anchor_pid or "").strip()

        if pid and (not payload.get("description") or not _extract_first_image_url(payload)):
            rows_map, _ = await self._fetch_inventory_rows([pid])
            row = rows_map.get(pid)
            if isinstance(row, dict):
                if row.get("product_name") and not payload.get("product_name"):
                    payload["product_name"] = row["product_name"]
                if row.get("description") and not payload.get("description"):
                    payload["description"] = row["description"]
                if not _extract_first_image_url(payload):
                    img = _unwrap_first_image(
                        row.get("image_url") or row.get("image_urls") or row.get("images")
                    )
                    if img:
                        payload["image_url"] = img

        product_name = str(
            payload.get("product_name") or payload.get("name") or ref_name or ""
        ).strip()
        description = str(payload.get("description") or "").strip()
        image_url = _extract_first_image_url(payload) or ""

        name_cat, name_cat_label = extract_primary_category(product_name)
        ptype = str(payload.get("product_type") or "").strip().lower()
        category = name_cat or (ptype if ptype and ptype != "khac" else "") or context.active_category
        category_label = (
            name_cat_label
            or _CATEGORY_LABELS.get(category, "")
            or context.active_category_label
        )
        substyle = _infer_substyle_from_payload(payload, category)
        desc_attrs = _extract_description_attributes(product_name, description, payload)

        profile: dict[str, Any] = {
            "product_id": pid,
            "product_name": product_name,
            "category": category,
            "category_label": category_label,
            "substyle": substyle,
            "length": desc_attrs["garment_length"] or str(payload.get("length") or "").strip(),
            "fit": str(payload.get("fit") or "").strip(),
            "materials": desc_attrs["materials"],
            "colors": list(payload.get("colors") or []),
            "styles": desc_attrs["styles"],
            "silhouettes": desc_attrs["silhouettes"],
            "silhouette_labels": desc_attrs["silhouette_labels"],
            "design_excerpt": desc_attrs["design_excerpt"],
            "product_line": desc_attrs["product_line"],
            "description": description[:400],
            "image_url": image_url,
            "source": "metadata",
        }

        cache_key = pid or image_url
        cached = self._garment_profile_cache.get(cache_key) if cache_key else None
        if cached:
            profile.update({k: v for k, v in cached.items() if v})
        else:
            needs_vision = bool(
                image_url
                and (
                    (category == "set_bo" and not substyle)
                    or len(description) < 40
                )
            )
            if needs_vision:
                vision = await self._analyze_garment_image(
                    image_url=image_url,
                    product_name=product_name,
                    description=description,
                    category=category_label or category,
                )
                if vision:
                    v_bottom = str(vision.get("bottom_type") or "").strip().lower()
                    if category == "set_bo" and v_bottom in ("quan_short", "quan_dai", "chan_vay"):
                        profile["substyle"] = v_bottom
                    elif not profile["substyle"] and v_bottom in ("quan_short", "quan_dai"):
                        profile["substyle"] = v_bottom
                    for key in ("top_type", "length", "fit", "material", "style", "summary", "search_query"):
                        val = str(vision.get(key) or "").strip()
                        if val:
                            profile[key] = val
                    profile["source"] = "metadata+vision"
                    if cache_key:
                        if len(self._garment_profile_cache) >= 256:
                            self._garment_profile_cache.pop(next(iter(self._garment_profile_cache)))
                        self._garment_profile_cache[cache_key] = {
                            k: profile.get(k)
                            for k in (
                                "substyle",
                                "top_type",
                                "length",
                                "fit",
                                "material",
                                "style",
                                "summary",
                                "search_query",
                                "source",
                            )
                            if profile.get(k)
                        }

        ref_queries = _build_reference_search_queries(profile)
        profile["search_queries"] = ref_queries
        profile["search_query"] = ref_queries[0] if ref_queries else ""
        return profile, ref_vector

    def _fetch_inventory_sync(self, product_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not self._product_supabase or not product_ids:
            return {}
        resp = (
            self._product_supabase.table("products")
            .select(
                "product_id, product_name, description, status, image_urls, original_price, discount_price, "
                "categories(name, status), "
                "product_variants(variant_id, size, color, stock_quantity, status)"
            )
            .in_("product_id", product_ids)
            .execute()
        )
        return {
            str(row["product_id"]): row
            for row in (resp.data or [])
            if row.get("product_id") is not None
        }

    async def _fetch_inventory_via_service(
        self, product_ids: list[str]
    ) -> tuple[dict[str, dict[str, Any]], set[str]]:
        base_url = settings.product_service_url.rstrip("/")
        if not base_url or not product_ids:
            return {}, set()

        semaphore = asyncio.Semaphore(6)

        async def fetch_one(
            client: httpx.AsyncClient, pid: str
        ) -> tuple[str, dict[str, Any] | None, bool]:
            async with semaphore:
                try:
                    resp = await client.get(f"{base_url}/product-detail/{quote(pid, safe='')}")
                    if resp.status_code == 404:
                        return pid, None, True
                    if resp.status_code != 200:
                        return pid, None, False
                    data = resp.json().get("data")
                    if not isinstance(data, dict):
                        return pid, None, False
                    normalized = {
                        **data,
                        "status": "active",
                        "categories": {"status": "active"},
                        "product_variants": data.get("variants") or [],
                        "image_urls": data.get("images") or data.get("image_urls") or [],
                    }
                    return pid, normalized, True
                except Exception as exc:
                    logger.debug("Product service inventory lookup failed for %s: %s", pid, exc)
                    return pid, None, False

        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                results = await asyncio.wait_for(
                    asyncio.gather(*(fetch_one(client, pid) for pid in product_ids)),
                    timeout=6.0,
                )
        except Exception as exc:
            logger.warning("Product service inventory batch lookup failed: %s", exc)
            return {}, set()

        rows: dict[str, dict[str, Any]] = {}
        verified_ids: set[str] = set()
        for pid, row, verified in results:
            if verified:
                verified_ids.add(pid)
                if row is not None:
                    rows[pid] = row
        return rows, verified_ids

    async def _fetch_inventory_rows(
        self, product_ids: list[str]
    ) -> tuple[dict[str, dict[str, Any]], set[str]]:
        unique_ids = list(dict.fromkeys(str(pid) for pid in product_ids if pid))[:30]
        if not unique_ids:
            return {}, set()

        if self._product_supabase:
            try:
                rows = await asyncio.wait_for(
                    asyncio.to_thread(self._fetch_inventory_sync, unique_ids),
                    timeout=4.0,
                )
                return rows, set(unique_ids)
            except Exception as exc:
                logger.warning("Failed to fetch live inventory from product Supabase: %s", exc)

        return await self._fetch_inventory_via_service(unique_ids)

    async def _verify_and_enrich_items(
        self,
        items: list[RetrievedItem],
        *,
        filter_out_of_stock: bool = False,
        pinned_ids: set[str] | None = None,
    ) -> list[RetrievedItem]:
        """Verify live stock quantities & enrich media/prices; optionally drop out-of-stock items."""
        if not items:
            return []

        product_ids = [str(item.product_id) for item in items if item.product_id]
        rows_map, verified_ids = await self._fetch_inventory_rows(product_ids)
        pinned_set = pinned_ids or set()
        kept: list[RetrievedItem] = []

        for item in items:
            pid = str(item.product_id) if item.product_id else ""
            if pid and pid in verified_ids:
                row = rows_map.get(pid)
                if row is not None:
                    summary = _summarize_inventory(row)
                    item.payload.update(summary)
                    if not item.image_url:
                        item.image_url = _unwrap_first_image(
                            row.get("image_url") or row.get("image_urls") or row.get("images")
                        )
                    if row.get("original_price") is not None:
                        item.original_price = row.get("original_price")
                    if row.get("discount_price") is not None:
                        item.discount_price = row.get("discount_price")
                else:
                    item.payload.update(
                        {
                            "stock_verified": True,
                            "is_active": False,
                            "in_stock": False,
                            "total_stock": 0,
                            "available_variants": [],
                            "sizes": [],
                            "colors": [],
                            "out_of_stock_sizes": [],
                            "out_of_stock_colors": [],
                        }
                    )
            else:
                item.payload["stock_verified"] = False

            if filter_out_of_stock and pid not in pinned_set:
                if item.payload.get("stock_verified") and not item.payload.get("in_stock", False):
                    continue
            kept.append(item)

        return kept

    async def _retrieve_order_confirm_products(self, context: PipelineContext) -> PipelineContext:
        """Fetch exact product cards (with images & prices) for products listed in order_confirm."""
        target_names = [
            name.strip() for name in (context.active_product_names or []) if str(name).strip()
        ]
        if context.clarify_topic == "order_add" or not target_names:
            context.retrieved_items = []
            context.matched = False
            return context

        try:
            query_vectors = await asyncio.wait_for(
                self.embedding_client.embed_batch(target_names, task="retrieval.query"),
                timeout=settings.embedding_timeout + 2,
            )
        except Exception as exc:
            logger.warning("Order confirm media lookup embedding skipped: %r", exc)
            context.retrieved_items = []
            context.matched = False
            return context

        ranked_lists = await asyncio.gather(
            *(
                asyncio.to_thread(
                    self.qdrant_client.search,
                    query_vector=vec,
                    limit=5,
                )
                for vec in query_vectors
            )
        )

        matched_hits: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        for name, ranked in zip(target_names, ranked_lists):
            for hit in ranked:
                key = _hit_dedup_key(hit)
                if key not in seen_keys and _matches_active_name(hit, [name]):
                    seen_keys.add(key)
                    matched_hits.append(dict(hit))
                    break

        items = [_build_retrieved_item(hit) for hit in matched_hits]
        items = await self._verify_and_enrich_items(items, filter_out_of_stock=False)
        context.active_product_ids = [item.product_id or item.id for item in items]
        context.retrieved_items = items
        context.matched = bool(items)
        return context

    async def _retrieve_compare_products(self, context: PipelineContext) -> PipelineContext:
        """Fetch exact product details (with stock & descriptions) for products being compared."""
        target_names = [
            name.strip() for name in (context.active_product_names or []) if str(name).strip()
        ]
        if not target_names:
            context.retrieved_items = []
            context.matched = False
            return context

        try:
            query_vectors = await asyncio.wait_for(
                self.embedding_client.embed_batch(target_names, task="retrieval.query"),
                timeout=settings.embedding_timeout + 2,
            )
        except Exception as exc:
            logger.warning("Compare product lookup embedding skipped: %r", exc)
            context.retrieved_items = []
            context.matched = False
            return context

        ranked_lists = await asyncio.gather(
            *(
                asyncio.to_thread(
                    self.qdrant_client.search,
                    query_vector=vec,
                    limit=10,
                )
                for vec in query_vectors
            )
        )

        matched_hits: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        for name, ranked in zip(target_names, ranked_lists):
            for hit in ranked:
                key = _hit_dedup_key(hit)
                if key not in seen_keys and _matches_active_name(hit, [name]):
                    seen_keys.add(key)
                    matched_hits.append(dict(hit))
                    break

        items = [_build_retrieved_item(hit) for hit in matched_hits]
        items = await self._verify_and_enrich_items(items, filter_out_of_stock=False)
        context.active_product_ids = [item.product_id or item.id for item in items]
        context.retrieved_items = items
        context.matched = bool(items)
        return context

    async def _semantic_rerank_hits(
        self,
        hits: list[dict[str, Any]],
        context: PipelineContext,
        user_text_body: str,
    ) -> list[dict[str, Any]]:
        """Cross-encoder rerank candidates against product descriptions and enforce open-ended constraints."""
        if (
            not hits
            or not self.reranker_client
            or not self.reranker_client.is_configured()
            or context.conversation_intent not in ("new_search", "alternative")
        ):
            return hits

        rerank_query = _build_rerank_query(context, user_text_body)
        if not rerank_query:
            return hits

        pool_size = min(len(hits), 20)
        pool = hits[:pool_size]
        docs = [_format_hit_for_rerank(h) for h in pool]
        ranked = await self.reranker_client.rerank(query=rerank_query, documents=docs, top_n=pool_size)
        if not ranked:
            return hits

        reranked: list[tuple[float, float, dict[str, Any]]] = []
        for idx, rel_score in ranked:
            hit = dict(pool[idx])
            payload = dict(hit.get("payload") or {})
            payload["rerank_score"] = round(rel_score, 4)
            hit["payload"] = payload
            base_score = min(1.0, max(0.0, float(hit.get("score", 0.0))))
            blended = round(0.80 * rel_score + 0.20 * base_score, 4)
            hit["score"] = blended
            reranked.append((rel_score, blended, hit))

        reranked.sort(key=lambda entry: (entry[1], entry[0]), reverse=True)

        if context.must_have_constraints:
            threshold = settings.reranker_min_score
            strong = [entry[2] for entry in reranked if entry[0] >= threshold]
            if strong:
                context.constraints_unmatched = False
                return strong
            context.constraints_unmatched = True
            return [entry[2] for entry in reranked[:3]]

        return [entry[2] for entry in reranked] + hits[pool_size:]

    async def run(self, context: PipelineContext) -> PipelineContext:
        if context.conversation_intent == 'styling':
            from app.services.styling_retrieval import retrieve_styling
            try:
                return await asyncio.wait_for(retrieve_styling(self, context), timeout=23)
            except asyncio.TimeoutError:
                context.outfits = []
                context.retrieved_items = []
                context.styling_notice = 'Việc kiểm tra sản phẩm đang chậm; bạn thử lại giúp mình nhé.'
                return context
        if context.conversation_intent == "order_confirm":
            return await self._retrieve_order_confirm_products(context)
        if context.conversation_intent == "compare" and context.active_product_names:
            return await self._retrieve_compare_products(context)
        queries = context.rewritten_queries or (
            [context.rewritten_query] if context.rewritten_query else [context.original_message]
        )
        queries = [q for q in queries if q.strip()]
        if not queries:
            context.retrieved_items = []
            context.matched = False
            return context

        search_queries = list(queries)
        ref_vector: list[float] | None = None
        ref_product_id = str(context.anchor_product_id or "").strip()
        _, user_text_body = _split_reply_product_prefix(context.original_message)

        if context.conversation_intent == "alternative" and (
            ref_product_id or context.reference_product_name
        ):
            ref_profile, ref_vector = await self._resolve_reference_product(context)
            if ref_profile:
                context.reference_product_profile = ref_profile
                if ref_profile.get("product_id"):
                    ref_product_id = str(ref_profile["product_id"]).strip()
                ref_name = str(ref_profile.get("product_name") or "").strip()
                if ref_name:
                    context.reference_product_name = ref_name
                    existing_excl = {n.casefold() for n in context.excluded_product_names}
                    if ref_name.casefold() not in existing_excl:
                        context.excluded_product_names = [ref_name, *context.excluded_product_names]
                if ref_profile.get("category") and not context.active_category:
                    context.active_category = str(ref_profile["category"])
                    context.active_category_label = str(ref_profile.get("category_label") or "")

                user_explicit_substyle = extract_explicit_substyle(
                    user_text_body, context.active_category
                )
                if not user_explicit_substyle and ref_profile.get("substyle"):
                    context.active_substyle = str(ref_profile["substyle"])

                ref_queries = list(ref_profile.get("search_queries") or [])
                if not ref_queries and ref_profile.get("search_query"):
                    ref_queries = [str(ref_profile["search_query"]).strip()]
                existing_q_cf = {q.casefold() for q in search_queries}
                for rq in reversed(ref_queries):
                    rq_clean = str(rq or "").strip()
                    if rq_clean and rq_clean.casefold() not in existing_q_cf:
                        search_queries.insert(0, rq_clean)
                        existing_q_cf.add(rq_clean.casefold())
                if context.active_substyle:
                    sub_q = _substyle_fallback_query(
                        context.active_category,
                        context.active_category_label,
                        context.active_substyle,
                        length=str(ref_profile.get("length") or ""),
                    )
                    if sub_q and sub_q.casefold() not in existing_q_cf:
                        search_queries.insert(0, sub_q)
                        existing_q_cf.add(sub_q.casefold())

        if context.conversation_intent == "followup" and context.active_product_names:
            existing_cf = {q.casefold() for q in search_queries}
            for name in context.active_product_names:
                if name.strip() and name.casefold() not in existing_cf:
                    search_queries.append(name.strip())
                    existing_cf.add(name.casefold())

        try:
            query_vectors = await asyncio.wait_for(
                self.embedding_client.embed_batch(search_queries, task="retrieval.query"),
                timeout=settings.embedding_timeout + 2,
            )
        except Exception as exc:
            # Embedding chậm/lỗi: bỏ qua tìm kiếm để vẫn trả lời được thay vì treo cả request.
            logger.warning("RetrievalWorker embedding skipped: %r", exc)
            context.retrieved_items = []
            context.matched = False
            return context

        context.category_exhausted = False
        personalize_active = context.conversation_intent in ("new_search", "alternative")
        cf_scores: dict[str, float] = {}
        if personalize_active:
            seed_ids = list(
                dict.fromkeys(
                    list(context.user_preferences.purchased_product_ids or [])
                    + list(context.user_preferences.feedback_liked_ids or [])
                    + list((context.guest_context or {}).get("wishlist_ids") or [])
                )
            )
            if seed_ids or context.user_id:
                try:
                    cf_scores = await asyncio.wait_for(
                        self.collaborative_service.recommend_for_user(
                            seed_product_ids=seed_ids,
                            target_user_id=context.user_id,
                        ),
                        timeout=2.0,
                    )
                except Exception as exc:
                    logger.debug("Collaborative filtering skipped: %r", exc)
        need_wider_pool = (
            context.conversation_intent == "alternative"
            or bool(context.excluded_product_names)
            or bool(context.active_category)
            or bool(context.price_filter)
        )
        if context.conversation_intent == "alternative" or context.excluded_product_names:
            per_query_limit = max(context.top_k * 6, 36)
        elif need_wider_pool:
            per_query_limit = max(context.top_k * 4, 20)
        else:
            per_query_limit = max(context.top_k * 2, 10)
        search_vectors = list(query_vectors)
        if ref_vector and context.conversation_intent == "alternative":
            search_vectors.append(ref_vector)

        ranked_lists = await asyncio.gather(
            *(
                asyncio.to_thread(
                    self.qdrant_client.search,
                    query_vector=vec,
                    limit=per_query_limit,
                )
                for vec in search_vectors
            )
        )

        rrf_limit = per_query_limit
        rrf_hits = (
            _rrf_merge(ranked_lists, top_k=rrf_limit, rrf_k=settings.rrf_k)
            if len(ranked_lists) > 1
            else ranked_lists[0][:rrf_limit]
        )
        if personalize_active:
            rrf_hits = _personalize_rerank(
                rrf_hits,
                context.user_preferences,
                context.explicit_override_traits,
                context.conversation_intent,
                active_category=context.active_category,
                cf_scores=cf_scores,
            )

        pinned_hits: list[dict[str, Any]] = []
        pinned_keys: set[str] = set()
        if context.conversation_intent == "followup" and context.active_product_names:
            for ranked in ranked_lists:
                for hit in ranked:
                    key = _hit_dedup_key(hit)
                    if key not in pinned_keys and _matches_active_name(hit, context.active_product_names):
                        pinned_keys.add(key)
                        pinned_hits.append(dict(hit))

        context.color_constraint_unmatched = False
        substyle = context.active_substyle or extract_explicit_substyle(
            user_text_body, context.active_category
        )
        strict_quan_dai = context.active_category == "quan_dai" and substyle == "quan_dai"

        candidate_cap = max(context.top_k * 3, 15)
        if pinned_hits:
            context.active_product_ids = [
                str((h.get("payload") or {}).get("product_id") or (h.get("payload") or {}).get("id") or h["id"])
                for h in pinned_hits
            ]
            pinned_id_set = set(context.active_product_ids)
            if len(context.active_product_names) >= 2 and len(pinned_hits) >= len(context.active_product_names):
                candidate_items = [_build_retrieved_item(hit) for hit in pinned_hits]
                items = await self._verify_and_enrich_items(
                    candidate_items,
                    filter_out_of_stock=False,
                    pinned_ids=pinned_id_set,
                )
            else:
                remaining_hits = [h for h in rrf_hits if _hit_dedup_key(h) not in pinned_keys]
                final_limit = max(context.top_k, len(pinned_hits) + 1)
                candidate_hits = (pinned_hits + remaining_hits)[: max(final_limit * 2, 12)]
                candidate_items = [_build_retrieved_item(hit) for hit in candidate_hits]
                items = await self._verify_and_enrich_items(
                    candidate_items,
                    filter_out_of_stock=True,
                    pinned_ids=pinned_id_set,
                )
                items = items[:final_limit]
        elif context.conversation_intent == "alternative":
            context.active_product_ids = []
            excluded = context.excluded_product_names or context.active_product_names

            def _is_excluded_hit(hit: dict[str, Any]) -> bool:
                if ref_product_id and _hit_dedup_key(hit) == ref_product_id:
                    return True
                return bool(excluded and _matches_active_name(hit, excluded))

            fresh_hits = [h for h in rrf_hits if not _is_excluded_hit(h)]
            had_same_cat_candidates = False
            if context.active_category:
                same_cat_fresh = [
                    h
                    for h in fresh_hits
                    if _matches_category(h, context.active_category, strict_quan_dai=strict_quan_dai)
                    and _matches_substyle(h, context.active_category, substyle)
                ]
                if len(same_cat_fresh) < context.top_k and substyle:
                    fallback_q = _substyle_fallback_query(
                        context.active_category,
                        context.active_category_label,
                        substyle,
                        length=str((context.reference_product_profile or {}).get("length") or ""),
                    )
                    if fallback_q:
                        try:
                            sub_vec = await asyncio.wait_for(
                                self.embedding_client.embed_batch([fallback_q], task="retrieval.query"),
                                timeout=settings.embedding_timeout,
                            )
                            if sub_vec:
                                sub_hits = await asyncio.to_thread(
                                    self.qdrant_client.search,
                                    query_vector=sub_vec[0],
                                    limit=per_query_limit,
                                )
                                seen_sub_keys = {_hit_dedup_key(h) for h in same_cat_fresh}
                                for h in sub_hits:
                                    k = _hit_dedup_key(h)
                                    if (
                                        k not in seen_sub_keys
                                        and not _is_excluded_hit(h)
                                        and _matches_category(
                                            h, context.active_category, strict_quan_dai=strict_quan_dai
                                        )
                                        and _matches_substyle(h, context.active_category, substyle)
                                    ):
                                        seen_sub_keys.add(k)
                                        same_cat_fresh.append(h)
                        except Exception as exc:
                            logger.warning("Substyle alternative fallback search failed: %r", exc)
                if same_cat_fresh:
                    if context.reference_product_profile:
                        same_cat_fresh = _rerank_by_reference_profile(
                            same_cat_fresh, context.reference_product_profile
                        )
                    hits = same_cat_fresh
                    had_same_cat_candidates = True
                else:
                    context.category_exhausted = True
                    hits = []
            else:
                hits = fresh_hits or rrf_hits
                if context.reference_product_profile and hits:
                    hits = _rerank_by_reference_profile(hits, context.reference_product_profile)
            if context.price_filter:
                hits = [h for h in hits if _matches_price_filter(h, context.price_filter)]
            if hits:
                hits = await self._semantic_rerank_hits(hits, context, user_text_body)
                items = await self._verify_with_color_constraint(
                    context=context,
                    hits=hits,
                    candidate_cap=candidate_cap,
                    per_query_limit=per_query_limit,
                    strict_quan_dai=strict_quan_dai,
                    substyle=substyle,
                    excluded=excluded,
                )
            else:
                items = []
            if had_same_cat_candidates and not items:
                context.category_exhausted = True
        else:
            context.active_product_ids = []
            if context.active_category:
                same_cat_hits = [
                    h
                    for h in rrf_hits
                    if _matches_category(h, context.active_category, strict_quan_dai=strict_quan_dai)
                    and _matches_substyle(h, context.active_category, substyle)
                ]
                if not same_cat_hits and (context.active_category_label or substyle):
                    fallback_q = _substyle_fallback_query(
                        context.active_category,
                        context.active_category_label,
                        substyle,
                    )
                    if fallback_q:
                        try:
                            cat_vec = await asyncio.wait_for(
                                self.embedding_client.embed_batch(
                                    [fallback_q],
                                    task="retrieval.query",
                                ),
                                timeout=settings.embedding_timeout,
                            )
                            if cat_vec:
                                cat_hits = await asyncio.to_thread(
                                    self.qdrant_client.search,
                                    query_vector=cat_vec[0],
                                    limit=per_query_limit,
                                )
                                same_cat_hits = [
                                    h
                                    for h in cat_hits
                                    if _matches_category(
                                        h, context.active_category, strict_quan_dai=strict_quan_dai
                                    )
                                    and _matches_substyle(h, context.active_category, substyle)
                                ]
                        except Exception as exc:
                            logger.warning("Category fallback search failed: %r", exc)
                hits = same_cat_hits
            else:
                hits = rrf_hits
            if context.price_filter:
                hits = [h for h in hits if _matches_price_filter(h, context.price_filter)]
            excluded_names = context.excluded_product_names or []
            if excluded_names:
                fresh_hits = [h for h in hits if not _matches_active_name(h, excluded_names)]
                if fresh_hits:
                    fresh_hits = await self._semantic_rerank_hits(fresh_hits, context, user_text_body)
                    items = await self._verify_with_color_constraint(
                        context=context,
                        hits=fresh_hits,
                        candidate_cap=candidate_cap,
                        per_query_limit=per_query_limit,
                        strict_quan_dai=strict_quan_dai,
                        substyle=substyle,
                        excluded=excluded_names,
                    )
                else:
                    items = []
                if not items and hits:
                    reranked_hits = await self._semantic_rerank_hits(hits, context, user_text_body)
                    items = await self._verify_with_color_constraint(
                        context=context,
                        hits=reranked_hits,
                        candidate_cap=candidate_cap,
                        per_query_limit=per_query_limit,
                        strict_quan_dai=strict_quan_dai,
                        substyle=substyle,
                        excluded=None,
                    )
            else:
                if hits:
                    hits = await self._semantic_rerank_hits(hits, context, user_text_body)
                items = await self._verify_with_color_constraint(
                    context=context,
                    hits=hits,
                    candidate_cap=candidate_cap,
                    per_query_limit=per_query_limit,
                    strict_quan_dai=strict_quan_dai,
                    substyle=substyle,
                    excluded=None,
                )

        if items and context.conversation_intent in ("new_search", "alternative"):
            items = _prioritize_recommended_size(items, context.user_preferences)

        context.retrieved_items = items
        context.matched = any(item.score > 0.05 for item in items)
        return context

    async def _verify_with_color_constraint(
        self,
        *,
        context: PipelineContext,
        hits: list[dict[str, Any]],
        candidate_cap: int,
        per_query_limit: int,
        strict_quan_dai: bool,
        substyle: str,
        excluded: list[str] | None,
    ) -> list[RetrievedItem]:
        """Prioritize and strictly filter in-stock items matching explicit color constraints."""
        raw_colors = (context.explicit_override_traits or {}).get("colors") or []
        explicit_colors = {str(c).strip().casefold() for c in raw_colors if c and str(c).strip()}
        if not explicit_colors:
            candidate_items = [_build_retrieved_item(hit) for hit in hits[:candidate_cap]]
            items = await self._verify_and_enrich_items(
                candidate_items,
                filter_out_of_stock=True,
            )
            items = _prioritize_recommended_size(items, context.user_preferences)
            return items[: context.top_k]

        color_hits = [h for h in hits if _hit_matches_colors(h, explicit_colors)]
        if color_hits:
            candidate_items = [_build_retrieved_item(hit) for hit in color_hits[:candidate_cap]]
            verified = await self._verify_and_enrich_items(
                candidate_items,
                filter_out_of_stock=True,
            )
            matched_items = [it for it in verified if _item_matches_colors(it, explicit_colors)]
            if matched_items:
                matched_items = _prioritize_recommended_size(matched_items, context.user_preferences)
                return matched_items[: context.top_k]

        color_phrase = " ".join(f"màu {str(c).strip().lower()}" for c in raw_colors if c)
        focused_q = f"{context.active_category_label} {color_phrase}".strip()
        if focused_q:
            try:
                color_vec = await asyncio.wait_for(
                    self.embedding_client.embed_batch([focused_q], task="retrieval.query"),
                    timeout=settings.embedding_timeout,
                )
                if color_vec:
                    extra_hits = await asyncio.to_thread(
                        self.qdrant_client.search,
                        query_vector=color_vec[0],
                        limit=max(per_query_limit, 15),
                    )
                    filtered_extra = [
                        h
                        for h in extra_hits
                        if (not excluded or not _matches_active_name(h, excluded))
                        and (
                            not context.active_category
                            or (
                                _matches_category(
                                    h, context.active_category, strict_quan_dai=strict_quan_dai
                                )
                                and _matches_substyle(h, context.active_category, substyle)
                            )
                        )
                        and (not context.price_filter or _matches_price_filter(h, context.price_filter))
                        and _hit_matches_colors(h, explicit_colors)
                    ]
                    if filtered_extra:
                        candidate_items = [
                            _build_retrieved_item(hit) for hit in filtered_extra[:candidate_cap]
                        ]
                        verified = await self._verify_and_enrich_items(
                            candidate_items,
                            filter_out_of_stock=True,
                        )
                        matched_items = [
                            it for it in verified if _item_matches_colors(it, explicit_colors)
                        ]
                        if matched_items:
                            return matched_items[: context.top_k]
            except Exception as exc:
                logger.warning("Color-focused fallback search failed: %r", exc)

        context.color_constraint_unmatched = True
        candidate_items = [_build_retrieved_item(hit) for hit in hits[:candidate_cap]]
        items = await self._verify_and_enrich_items(
            candidate_items,
            filter_out_of_stock=True,
        )
        items = _prioritize_recommended_size(items, context.user_preferences)
        return items[: context.top_k]

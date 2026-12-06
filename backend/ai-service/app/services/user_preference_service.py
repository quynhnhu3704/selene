import asyncio
import logging
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from supabase import Client, create_client

from app.clients.memory_client import MemoryClient
from app.core.config import settings
from app.schemas.context import UserPreferenceProfile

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


def _create_optional_client(url: str, key: str) -> Client | None:
    clean_url = (url or "").strip()
    clean_key = (key or "").strip()
    if not clean_url or not clean_key:
        return None
    try:
        return create_client(clean_url, clean_key)
    except Exception as exc:
        logger.warning("Failed to initialize Supabase client for %s: %s", clean_url, exc)
        return None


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


class UserPreferenceService:
    """Aggregates user fashion preferences from profile, orders, wishlist, searches, and memory."""

    def __init__(self, memory_client: MemoryClient | None = None) -> None:
        self.memory_client = memory_client
        self._auth_supabase = _create_optional_client(
            settings.user_supabase_url or settings.auth_supabase_url,
            settings.user_supabase_key or settings.auth_supabase_key,
        )
        self._order_supabase = _create_optional_client(
            settings.order_supabase_url,
            settings.order_supabase_key,
        )
        self._product_supabase = _create_optional_client(
            settings.product_supabase_url or settings.supabase_url,
            settings.product_supabase_key or settings.supabase_key,
        )

    def _fetch_profile_sync(self, account_id: str) -> dict[str, Any]:
        if not self._auth_supabase or not account_id:
            return {}
        try:
            resp = (
                self._auth_supabase.table("user_profiles")
                .select("gender, dob")
                .eq("account_id", str(account_id))
                .limit(1)
                .execute()
            )
            rows = resp.data or []
            return rows[0] if rows else {}
        except Exception as exc:
            logger.warning("Failed to fetch user_profiles for %s: %s", account_id, exc)
            return {}

    def _fetch_recent_orders_sync(self, account_id: str, days: int = 180) -> list[dict[str, Any]]:
        if not self._order_supabase or not account_id:
            return []
        try:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
            resp = (
                self._order_supabase.table("orders")
                .select("order_id, status, created_at, order_items(product_id, product_name, size, color, unit_price, quantity)")
                .eq("account_id", str(account_id))
                .gte("created_at", cutoff)
                .neq("status", "cancelled")
                .order("created_at", desc=True)
                .limit(20)
                .execute()
            )
            return resp.data or []
        except Exception as exc:
            logger.warning("Failed to fetch orders for %s: %s", account_id, exc)
            return []

    def _fetch_products_by_ids_sync(self, product_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not self._product_supabase or not product_ids:
            return {}
        try:
            resp = (
                self._product_supabase.table("products")
                .select("product_id, product_name, description, original_price, discount_price, categories(name)")
                .in_("product_id", [str(pid) for pid in product_ids if pid])
                .execute()
            )
            rows = resp.data or []
            return {str(row["product_id"]): row for row in rows if row.get("product_id")}
        except Exception as exc:
            logger.warning("Failed to enrich products %s: %s", product_ids[:3], exc)
            return {}

    def _fetch_wishlist_sync(self, account_id: str) -> list[dict[str, Any]]:
        wishlist_client = self._auth_supabase or self._product_supabase
        if not wishlist_client or not account_id:
            return []
        try:
            resp = (
                wishlist_client.table("user_wishlists")
                .select("product_id, created_at")
                .eq("account_id", str(account_id))
                .order("created_at", desc=True)
                .limit(20)
                .execute()
            )
            rows = resp.data or []
            pids = [str(r["product_id"]) for r in rows if r.get("product_id")]
            product_map = self._fetch_products_by_ids_sync(pids)
            return [product_map[pid] for pid in pids if pid in product_map]
        except Exception as exc:
            logger.warning("Failed to fetch user_wishlists for %s: %s", account_id, exc)
            return []

    def _fetch_search_history_sync(self, account_id: str) -> list[dict[str, Any]]:
        search_client = self._auth_supabase or self._product_supabase
        if not search_client or not account_id:
            return []
        try:
            resp = (
                search_client.table("user_search_history")
                .select("keyword, filters_json, created_at")
                .eq("account_id", str(account_id))
                .order("created_at", desc=True)
                .limit(20)
                .execute()
            )
            return resp.data or []
        except Exception as exc:
            logger.warning("Failed to fetch user_search_history for %s: %s", account_id, exc)
            return []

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
    ) -> UserPreferenceProfile:
        guest = guest_context or {}

        profile_row: dict[str, Any] = {}
        orders: list[dict[str, Any]] = []
        wishlist_products: list[dict[str, Any]] = []
        search_rows: list[dict[str, Any]] = []
        memory_text = (existing_memory or "").strip()

        if user_id:
            tasks = [
                asyncio.to_thread(self._fetch_profile_sync, user_id),
                asyncio.to_thread(self._fetch_recent_orders_sync, user_id),
                asyncio.to_thread(self._fetch_wishlist_sync, user_id),
                asyncio.to_thread(self._fetch_search_history_sync, user_id),
            ]
            if not memory_text and self.memory_client and self.memory_client.is_configured():
                tasks.append(self.memory_client.get_user_memory(user_id))
            results = await asyncio.gather(*tasks, return_exceptions=True)

            profile_row = results[0] if isinstance(results[0], dict) else {}
            orders = results[1] if isinstance(results[1], list) else []
            wishlist_products = results[2] if isinstance(results[2], list) else []
            search_rows = results[3] if isinstance(results[3], list) else []
            if len(results) > 4 and isinstance(results[4], str):
                memory_text = results[4].strip()

        # Fallback/supplement for guest users (or logged-in users with local guest context)
        guest_wishlist_ids = [
            str(pid).strip() for pid in (guest.get("wishlist_ids") or []) if str(pid).strip()
        ]
        if guest_wishlist_ids and not wishlist_products:
            product_map = await asyncio.to_thread(
                self._fetch_products_by_ids_sync, guest_wishlist_ids[:20]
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
        if gender or age_group:
            sources_used.append("profile")

        # 1. Search history (highest weight = 3.0 for recent intent)
        if search_rows:
            sources_used.append("search_history")
            for idx, row in enumerate(search_rows):
                weight = 3.0 if idx < 10 else 2.0
                kw = str(row.get("keyword") or "").strip()
                if kw:
                    self._score_text(
                        kw, weight, category_scores, style_scores, length_scores, fit_scores, color_scores
                    )
                    if _OCCASION_HINT_RE.search(kw):
                        has_occasion_signal = True
                    if _MATERIAL_HINT_RE.search(kw):
                        has_material_signal = True

                filters = row.get("filters_json") or {}
                if isinstance(filters, dict):
                    for cat in filters.get("categories") or []:
                        category_scores[str(cat).strip()] += weight
                    for col in filters.get("colors") or []:
                        color_scores[str(col).strip()] += weight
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

        # 3. Orders (weight = 1.5)
        if orders:
            sources_used.append("orders")
            for order in orders:
                for item in order.get("order_items") or []:
                    qty = max(int(item.get("quantity") or 1), 1)
                    name = str(item.get("product_name") or "").strip()
                    self._score_text(
                        name, 1.5, category_scores, style_scores, length_scores, fit_scores, color_scores
                    )
                    sz = str(item.get("size") or "").strip()
                    if sz:
                        size_counts[sz] += qty
                    col = str(item.get("color") or "").strip()
                    if col:
                        color_scores[col] += 1.5
                    unit_price = item.get("unit_price")
                    if unit_price is not None:
                        try:
                            prices.append(float(unit_price))
                        except (TypeError, ValueError):
                            pass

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

        # Avoided traits (negative preference signals when one side strongly dominates)
        avoided_traits: dict[str, list[str]] = {}
        if length_scores.get("ngan", 0.0) >= 3.0 and length_scores.get("dai", 0.0) == 0.0:
            avoided_traits["lengths"] = ["dai"]
        elif length_scores.get("dai", 0.0) >= 3.0 and length_scores.get("ngan", 0.0) == 0.0:
            avoided_traits["lengths"] = ["ngan"]

        if fit_scores.get("om", 0.0) >= 3.0 and fit_scores.get("suong", 0.0) == 0.0 and fit_scores.get("xoe", 0.0) == 0.0:
            avoided_traits["fits"] = ["suong", "xoe"]
        elif (fit_scores.get("suong", 0.0) + fit_scores.get("xoe", 0.0)) >= 3.0 and fit_scores.get("om", 0.0) == 0.0:
            avoided_traits["fits"] = ["om"]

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

        if not sources_used and populated_dims == 0:
            confidence_level = "empty"
        elif populated_dims >= 3 and len(sources_used) >= 2:
            confidence_level = "high"
        elif populated_dims >= 2 or max_signal >= 4.5:
            confidence_level = "medium"
        else:
            confidence_level = "low"

        summary_parts: list[str] = []
        if gender:
            summary_parts.append(f"Giới tính: {gender}")
        if age_group:
            summary_parts.append(f"Độ tuổi: {age_group}")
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
            preferred_categories=preferred_categories,
            preferred_styles=preferred_styles,
            preferred_lengths=preferred_lengths,
            preferred_fits=preferred_fits,
            preferred_colors=preferred_colors,
            price_range=price_range,
            usual_sizes=usual_sizes,
            avoided_traits=avoided_traits,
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
        if _OCCASION_HINT_RE.search(text):
            parts.append(f"dịp mặc: {text[:120]}")
        elif _MATERIAL_HINT_RE.search(text):
            parts.append(f"chất liệu: {text[:120]}")

        return "; ".join(parts)

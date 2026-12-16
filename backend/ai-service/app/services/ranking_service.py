import re
from collections import defaultdict
from typing import Any

from app.schemas.context import UserPreferenceProfile

# Complementary wardrobe pairs: if customer already owns key, boost complementary categories.
_WARDROBE_COMPLEMENTS: dict[str, tuple[str, ...]] = {
    "chân váy": ("áo", "áo sơ mi", "áo khoác"),
    "quần": ("áo", "áo sơ mi", "áo khoác"),
    "quần short": ("áo", "áo thun", "áo sơ mi"),
    "áo": ("chân váy", "quần", "áo khoác"),
    "áo sơ mi": ("chân váy", "quần", "áo khoác"),
    "đầm / váy": ("áo khoác",),
}

_OCCASION_TO_STYLES: dict[str, set[str]] = {
    "cong_so": {"cong_so"},
    "du_tiec": {"du_tiec", "nu_tinh"},
    "di_choi": {"nang_dong", "nu_tinh"},
    "du_lich": {"di_bien", "nang_dong"},
    "di_hoc": {"nang_dong", "cong_so"},
    "mac_nha": {"nang_dong"},
}

_HOT_MATERIALS_RE = re.compile(r"\blinen\b|\bcotton\b|\bvoan\b|\blụa\b|thoáng\s*mát|thun\s*lạnh", re.IGNORECASE)
_COLD_MATERIALS_RE = re.compile(r"\btweed\b|vải\s*dạ|\blen\b|\bnỉ\b|áo\s*khoác|blazer|măng\s*tô|tay\s*dài", re.IGNORECASE)


def _hit_product_id(hit: dict[str, Any]) -> str:
    payload = hit.get("payload") or {}
    return str(payload.get("product_id") or payload.get("id") or hit.get("id") or "").strip()


def _hit_text_blob(hit: dict[str, Any]) -> str:
    payload = hit.get("payload") or {}
    return " ".join(
        str(payload.get(k) or "")
        for k in ("product_name", "name", "title", "description", "text", "category_name")
    )


def _matches_explicit_color(
    item_colors: set[str],
    blob_cf: str,
    explicit_colors: set[str],
) -> bool:
    for ec in explicit_colors:
        if any(ec in ic or ic in ec for ic in item_colors):
            return True
        if re.search(rf"(?<!\w){re.escape(ec)}(?!\w)", blob_cf):
            return True
    return False


def _matches_category_key(hit: dict[str, Any], target_category: str) -> bool:
    if not target_category:
        return True
    payload = hit.get("payload") or {}
    cat_key = str(payload.get("category_key") or payload.get("product_type") or "").strip().casefold()
    if cat_key:
        if target_category == "quan_dai":
            return cat_key in {"quan_dai", "quan_short"}
        return cat_key == target_category
    cat_name = str(payload.get("category_name") or payload.get("category") or "").casefold()
    return target_category.replace("_", " ") in cat_name


def dynamic_rerank(
    hits: list[dict[str, Any]],
    prefs: UserPreferenceProfile,
    explicit_override_traits: dict[str, list[str]] | None = None,
    conversation_intent: str = "new_search",
    active_category: str = "",
    cf_scores: dict[str, float] | None = None,
    context_signals: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Dynamic multi-signal ranking combining semantic relevance, profile affinity,
    context (occasion/climate), purchase history, collaborative filtering, feedback learning,
    and diversity regularization.
    """
    if not hits or conversation_intent not in ("new_search", "alternative"):
        return hits

    overrides = explicit_override_traits or {}
    cf_map = cf_scores or {}
    ctx_sig = context_signals or prefs.context_signals or {}

    # Dynamic weight adaptation by user data richness & intent
    if prefs.confidence_level in ("medium", "high"):
        profile_w = 1.0
        cf_w = 0.25
    elif prefs.confidence_level == "low":
        profile_w = 0.55
        cf_w = 0.20
    else:
        profile_w = 0.0
        cf_w = 0.18

    if conversation_intent == "alternative":
        diversity_penalty_step = 0.06
    else:
        diversity_penalty_step = 0.03

    explicit_lengths = set(overrides.get("lengths") or [])
    explicit_fits = set(overrides.get("fits") or [])
    explicit_colors = {c.casefold() for c in (overrides.get("colors") or [])}

    pref_categories_cf = [c.casefold() for c in prefs.preferred_categories if c]
    pref_colors_cf = {c.casefold() for c in prefs.preferred_colors if c}
    pref_styles = set(prefs.preferred_styles)
    pref_lengths = set(prefs.preferred_lengths)
    pref_fits = set(prefs.preferred_fits)

    avoided_lengths = set(prefs.avoided_traits.get("lengths") or []) - explicit_lengths
    avoided_fits = set(prefs.avoided_traits.get("fits") or []) - explicit_fits
    avoided_colors = {c.casefold() for c in (prefs.avoided_traits.get("colors") or [])} - explicit_colors
    avoided_styles = set(prefs.avoided_traits.get("styles") or [])

    purchased_set = set(prefs.purchased_product_ids or [])
    liked_set = set(prefs.feedback_liked_ids or [])
    disliked_set = set(prefs.feedback_disliked_ids or [])
    trait_weights = prefs.feedback_trait_weights or {}

    complement_targets: set[str] = set()
    for owned_cat in prefs.purchased_categories or []:
        for comp in _WARDROBE_COMPLEMENTS.get(owned_cat.casefold(), ()):
            complement_targets.add(comp)

    target_sizes = {
        s.strip().casefold()
        for s in ([prefs.recommended_size] if prefs.recommended_size else []) + list(prefs.usual_sizes or [])
        if s and s.strip()
    }

    occasion = str(ctx_sig.get("occasion") or "").strip()
    climate = str(ctx_sig.get("climate") or "").strip()
    occasion_styles = _OCCASION_TO_STYLES.get(occasion, set())

    scored_candidates: list[dict[str, Any]] = []
    for idx, hit in enumerate(hits):
        payload = dict(hit.get("payload") or {})
        pid = _hit_product_id(hit)
        base_score = float(hit.get("score", 0.0))
        reasons: list[str] = []

        item_length = str(payload.get("length") or "").strip()
        item_fit = str(payload.get("fit") or "").strip()
        item_styles = set(payload.get("styles") or [])
        item_cat = str(payload.get("category_name") or payload.get("category") or "").casefold()
        item_colors = {str(c).strip().casefold() for c in (payload.get("colors") or []) if c}
        item_sizes = {str(s).strip().casefold() for s in (payload.get("sizes") or []) if s}
        blob = _hit_text_blob(hit)

        # 1. Profile Affinity
        profile_delta = 0.0
        if profile_w > 0.0:
            if item_length and not explicit_lengths:
                if item_length in pref_lengths:
                    profile_delta += 0.16
                    reasons.append("Độ dài hợp gu của bạn")
                elif item_length in avoided_lengths:
                    profile_delta -= 0.32

            if item_fit and not explicit_fits:
                if item_fit in pref_fits:
                    profile_delta += 0.14
                    reasons.append("Phom dáng tôn vóc dáng")
                elif item_fit in avoided_fits:
                    profile_delta -= 0.25

            if pref_styles and item_styles.intersection(pref_styles):
                profile_delta += 0.14
                reasons.append("Đúng phong cách bạn thích")

            if avoided_styles and item_styles.intersection(avoided_styles):
                profile_delta -= 0.22

            if active_category:
                if _matches_category_key(hit, active_category):
                    profile_delta += 0.12
                else:
                    profile_delta -= 0.20
            elif item_cat and any(cat in item_cat or item_cat in cat for cat in pref_categories_cf):
                profile_delta += 0.10

            if pref_colors_cf and item_colors.intersection(pref_colors_cf):
                profile_delta += 0.10
                reasons.append("Màu sắc hợp tông da / sở thích")

            if avoided_colors and item_colors.intersection(avoided_colors):
                profile_delta -= 0.30

            if target_sizes and item_sizes and any(
                ts in isz or isz in ts or ts.replace("size ", "") == isz.replace("size ", "")
                for ts in target_sizes
                for isz in item_sizes
            ):
                profile_delta += 0.08
                if prefs.recommended_size:
                    reasons.append(f"Còn size gợi ý ({prefs.recommended_size})")

            price = payload.get("discount_price") or payload.get("price") or payload.get("original_price")
            if prefs.price_range and price is not None:
                try:
                    p_val = float(price)
                    if prefs.price_range["min"] <= p_val <= prefs.price_range["max"]:
                        profile_delta += 0.09
                except (TypeError, ValueError):
                    pass

        profile_score = profile_delta * profile_w

        # 2. Context-Aware Score (Occasion + Climate/Weather + Explicit Turn Traits)
        context_score = 0.0
        if explicit_colors:
            if _matches_explicit_color(item_colors, blob.casefold(), explicit_colors):
                context_score += 0.35
                reasons.append("Đúng màu sắc đang tìm")
            else:
                context_score -= 0.20
        if explicit_lengths and item_length and item_length in explicit_lengths:
            context_score += 0.18
        if explicit_fits and item_fit and item_fit in explicit_fits:
            context_score += 0.18
        if occasion_styles and item_styles.intersection(occasion_styles):
            context_score += 0.12
            reasons.append("Hợp dịp mặc bạn đang tìm")
        if climate == "hot":
            if _HOT_MATERIALS_RE.search(blob) or item_length == "ngan":
                context_score += 0.08
            elif _COLD_MATERIALS_RE.search(blob):
                context_score -= 0.10
        elif climate in ("cold", "transition"):
            if _COLD_MATERIALS_RE.search(blob) or item_length in ("midi", "dai"):
                context_score += 0.08

        # 3. Purchase History Intelligence (Avoid duplicate + Complement wardrobe)
        history_score = 0.0
        if pid and pid in purchased_set:
            history_score -= 0.30
        elif complement_targets and item_cat and any(t in item_cat for t in complement_targets):
            history_score += 0.10
            reasons.append("Dễ phối cùng đồ bạn đã mua")

        # 4. Collaborative Filtering Score
        cf_val = float(cf_map.get(pid, 0.0)) if pid else 0.0
        cf_score = cf_val * cf_w
        if cf_val >= 0.35:
            reasons.append("Nhiều khách có gu tương tự cũng chọn")

        # 5. Feedback-based Learning Score
        feedback_score = 0.0
        if pid and pid in liked_set:
            feedback_score += 0.22
        elif pid and pid in disliked_set:
            feedback_score -= 0.45

        for c in item_colors:
            w = trait_weights.get(f"color:{c.title()}", 0.0) or trait_weights.get(f"color:{c}", 0.0)
            feedback_score += max(min(w * 0.04, 0.10), -0.15)
        if item_fit:
            feedback_score += max(min(trait_weights.get(f"fit:{item_fit}", 0.0) * 0.04, 0.10), -0.15)
        if item_length:
            feedback_score += max(min(trait_weights.get(f"length:{item_length}", 0.0) * 0.04, 0.10), -0.15)

        total_score = max(
            0.0,
            base_score + profile_score + context_score + history_score + cf_score + feedback_score,
        )

        adjusted = dict(hit)
        adjusted["_orig_idx"] = idx
        adjusted["_pre_div_score"] = total_score
        adjusted["_cat_color_key"] = (item_cat, next(iter(item_colors), ""))
        payload["personalization_reasons"] = list(dict.fromkeys(reasons))[:3]
        payload["ranking_breakdown"] = {
            "semantic": round(base_score, 4),
            "profile": round(profile_score, 4),
            "context": round(context_score, 4),
            "purchase_history": round(history_score, 4),
            "collaborative": round(cf_score, 4),
            "feedback": round(feedback_score, 4),
        }
        adjusted["payload"] = payload
        scored_candidates.append(adjusted)

    # 6. Greedy diversity-regularized selection (MMR-lite)
    remaining = sorted(
        scored_candidates,
        key=lambda h: (h["_pre_div_score"], -h["_orig_idx"]),
        reverse=True,
    )
    selected: list[dict[str, Any]] = []
    seen_cat_color: dict[tuple[str, str], int] = defaultdict(int)
    while remaining:
        best_pos = 0
        best_val = -1.0
        for i, cand in enumerate(remaining[:12]):
            key = cand["_cat_color_key"]
            div_pen = seen_cat_color[key] * diversity_penalty_step if key[0] else 0.0
            eff = max(0.0, cand["_pre_div_score"] - div_pen)
            if eff > best_val:
                best_val = eff
                best_pos = i
        chosen = remaining.pop(best_pos)
        seen_cat_color[chosen["_cat_color_key"]] += 1
        chosen["score"] = round(best_val, 4)
        chosen.pop("_orig_idx", None)
        chosen.pop("_pre_div_score", None)
        chosen.pop("_cat_color_key", None)
        selected.append(chosen)

    return selected

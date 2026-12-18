import asyncio
import logging
import math
import re
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

SIGNAL_WEIGHTS: dict[str, float] = {
    "purchase": 3.0,
    "add_to_cart": 2.0,
    "like": 1.8,
    "click": 0.6,
    "skip": -0.5,
    "dislike": -2.5,
}

POSITIVE_REACTIONS = {"like", "love", "heart", "thumbs_up", "care", "wow", "👍", "❤️", "❤", "😍", "🔥", "🥰"}
NEGATIVE_REACTIONS = {"dislike", "thumbs_down", "angry", "sad", "👎", "😡", "😞", "💔"}

_NEGATIVE_COLOR_RE = re.compile(
    r"(?:không\s+(?:thích|hợp|mặc)|tránh|đừng(?:\s+gợi\s+ý)?|ghét)\s*(?:màu\s*|tông\s*)?"
    r"(đen|trắng|kem|be|nude|đỏ|hồng|xanh\s+lá|xanh|vàng|nâu|xám|ghi|tím|cam)",
    re.IGNORECASE,
)
_NEGATIVE_FIT_RULES: list[tuple[str, str]] = [
    (r"(?:không\s+(?:thích|mặc)|tránh|đừng(?:\s+gợi\s+ý)?|ghét)\s*(?:đồ\s*|phom\s*|dáng\s*)?(?:ôm|bó|body|bodycon)", "om"),
    (r"(?:không\s+(?:thích|mặc)|tránh|đừng(?:\s+gợi\s+ý)?|ghét)\s*(?:đồ\s*|phom\s*|dáng\s*)?(?:xòe|bồng|xếp\s*ly)", "xoe"),
    (r"(?:không\s+(?:thích|mặc)|tránh|đừng(?:\s+gợi\s+ý)?|ghét)\s*(?:đồ\s*|phom\s*|dáng\s*)?(?:suông|rộng|oversize)", "suong"),
]
_NEGATIVE_LENGTH_RULES: list[tuple[str, str]] = [
    (r"(?:không\s+(?:thích|mặc)|tránh|đừng(?:\s+gợi\s+ý)?|ghét)\s*(?:đồ\s*|váy\s*|đầm\s*|dáng\s*)?(?:ngắn|mini|trên\s+gối|croptop)", "ngan"),
    (r"(?:không\s+(?:thích|mặc)|tránh|đừng(?:\s+gợi\s+ý)?|ghét)\s*(?:đồ\s*|váy\s*|đầm\s*|dáng\s*)?(?:dài|maxi|chấm\s+gót)", "dai"),
    (r"(?:không\s+(?:thích|mặc)|tránh|đừng(?:\s+gợi\s+ý)?|ghét)\s*(?:đồ\s*|váy\s*|đầm\s*|dáng\s*)?(?:midi|qua\s+gối)", "midi"),
]
_NEGATIVE_STYLE_RULES: list[tuple[str, str]] = [
    (r"(?:không\s+(?:thích|mặc)|tránh|đừng(?:\s+gợi\s+ý)?|ghét)\s*(?:đồ\s*|phong\s*cách\s*)?(?:bánh\s+bèo|bèo\s+nhún|ren)", "nu_tinh"),
    (r"(?:không\s+(?:thích|mặc)|tránh|đừng(?:\s+gợi\s+ý)?|ghét)\s*(?:đồ\s*|phong\s*cách\s*)?(?:công\s+sở|văn\s+phòng)", "cong_so"),
    (r"(?:không\s+(?:thích|mặc)|tránh|đừng(?:\s+gợi\s+ý)?|ghét)\s*(?:đồ\s*|phong\s*cách\s*)?(?:dự\s+tiệc|sang\s+trọng|hở)", "du_tiec"),
]

_COLOR_NORMALIZE = {
    "đen": "Đen",
    "trắng": "Trắng",
    "kem": "Trắng",
    "be": "Be",
    "nude": "Be",
    "đỏ": "Đỏ",
    "hồng": "Hồng",
    "xanh lá": "Xanh lá",
    "xanh": "Xanh",
    "vàng": "Vàng",
    "nâu": "Nâu",
    "xám": "Xám",
    "ghi": "Xám",
    "tím": "Tím",
    "cam": "Cam",
}

_IMPLICIT_POS_RE = re.compile(
    r"(?:ưng|thích|đẹp\s+quá|hợp\s+ý|chốt|lấy)\s+(?:mẫu|cái|bộ|chiếc)\s+([^\n,.!?]{3,60})",
    re.IGNORECASE,
)
_IMPLICIT_NEG_RE = re.compile(
    r"(?:không\s+thích|chưa\s+ưng|xấu|bỏ\s+qua|đổi)\s+(?:mẫu|cái|bộ|chiếc)\s+([^\n,.!?]{3,60})",
    re.IGNORECASE,
)


_SUPABASE_QUERY_TIMEOUT = 5.0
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
            "Content-Type": "application/json",
        },
    )


def _time_decay_weight(created_at_raw: Any, half_life_days: float = 45.0) -> float:
    if not created_at_raw:
        return 1.0
    try:
        ts_str = str(created_at_raw).replace("Z", "+00:00")
        dt = datetime.fromisoformat(ts_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age_days = max((datetime.now(timezone.utc) - dt).total_seconds() / 86400.0, 0.0)
        return math.exp(-age_days / max(half_life_days, 1.0))
    except Exception:
        return 1.0


def extract_negative_traits_from_texts(texts: list[str]) -> dict[str, list[str]]:
    """Extract explicit negative preferences (colors, fits, lengths, styles) from user texts."""
    avoided: dict[str, list[str]] = defaultdict(list)
    for raw in texts:
        text = (raw or "").strip()
        if not text:
            continue
        for match in _NEGATIVE_COLOR_RE.finditer(text):
            color_key = _COLOR_NORMALIZE.get(match.group(1).casefold().strip(), match.group(1).strip().title())
            if color_key not in avoided["colors"]:
                avoided["colors"].append(color_key)
        for pattern, label in _NEGATIVE_FIT_RULES:
            if re.search(pattern, text, re.IGNORECASE) and label not in avoided["fits"]:
                avoided["fits"].append(label)
        for pattern, label in _NEGATIVE_LENGTH_RULES:
            if re.search(pattern, text, re.IGNORECASE) and label not in avoided["lengths"]:
                avoided["lengths"].append(label)
        for pattern, label in _NEGATIVE_STYLE_RULES:
            if re.search(pattern, text, re.IGNORECASE) and label not in avoided["styles"]:
                avoided["styles"].append(label)
    return {k: v for k, v in avoided.items() if v}


class FeedbackService:
    """Stores and aggregates explicit + implicit user feedback for feedback-based learning."""

    def __init__(self) -> None:
        self._chat_supabase_cfg = _build_supabase_config(
            settings.supabase_url,
            settings.supabase_key,
        )
        # In-memory store ensures instant feedback learning even without DB migration.
        self._memory_events: dict[str, list[dict[str, Any]]] = defaultdict(list)

    async def _rest_get(self, table: str, params: dict[str, str]) -> list[dict[str, Any]]:
        if not self._chat_supabase_cfg:
            return []
        base_url, headers = self._chat_supabase_cfg
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(_SUPABASE_QUERY_TIMEOUT, connect=_SUPABASE_CONNECT_TIMEOUT),
                http2=False,
            ) as client:
                resp = await client.get(f"{base_url}/{table}", headers=headers, params=params)
                if resp.status_code >= 400:
                    logger.debug("%s query returned %s", table, resp.status_code)
                    return []
                data = resp.json()
                return data if isinstance(data, list) else []
        except Exception as exc:
            logger.debug("%s query skipped: %s", table, exc)
            return []

    async def _persist_feedback_async(self, event: dict[str, Any]) -> None:
        if not self._chat_supabase_cfg:
            return
        base_url, headers = self._chat_supabase_cfg
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(_SUPABASE_QUERY_TIMEOUT, connect=_SUPABASE_CONNECT_TIMEOUT),
                http2=False,
            ) as client:
                await client.post(f"{base_url}/ai_user_feedback", headers=headers, json=event)
        except Exception as exc:
            logger.debug("ai_user_feedback table insert skipped: %s", exc)

    async def record_feedback(
        self,
        account_id: str,
        signal_type: str,
        product_id: str | None = None,
        outfit_id: str | None = None,
        message_id: str | None = None,
        traits: dict[str, Any] | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        """Record an explicit feedback signal for an account."""
        clean_signal = (signal_type or "like").strip().lower()
        if clean_signal not in SIGNAL_WEIGHTS:
            clean_signal = "like"

        event = {
            "account_id": str(account_id),
            "signal_type": clean_signal,
            "weight": SIGNAL_WEIGHTS[clean_signal],
            "product_id": str(product_id) if product_id else None,
            "outfit_id": str(outfit_id) if outfit_id else None,
            "message_id": str(message_id) if message_id else None,
            "traits": traits or {},
            "reason": (reason or "").strip()[:300],
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

        events = self._memory_events[str(account_id)]
        events.append(event)
        if len(events) > 200:
            self._memory_events[str(account_id)] = events[-200:]

        if self._chat_supabase_cfg:
            await self._persist_feedback_async(event)

        return event

    async def _fetch_db_feedback_async(self, account_id: str) -> list[dict[str, Any]]:
        if not self._chat_supabase_cfg or not account_id:
            return []
        return await self._rest_get(
            "ai_user_feedback",
            {
                "select": "signal_type,weight,product_id,traits,reason,created_at",
                "account_id": f"eq.{account_id}",
                "order": "created_at.desc",
                "limit": "100",
            },
        )

    async def _fetch_message_reactions_async(self, account_id: str) -> list[dict[str, Any]]:
        if not self._chat_supabase_cfg or not account_id:
            return []
        return await self._rest_get(
            "message_reactions",
            {
                "select": "message_id,reaction,created_at",
                "account_id": f"eq.{account_id}",
                "order": "created_at.desc",
                "limit": "50",
            },
        )

    async def get_user_feedback_summary(
        self,
        account_id: str | None = None,
        history: list[dict[str, str]] | None = None,
        current_message: str = "",
    ) -> dict[str, Any]:
        """Aggregate explicit feedback, chat reactions, and implicit conversation signals."""
        product_scores: dict[str, float] = defaultdict(float)
        trait_weights: dict[str, float] = defaultdict(float)
        implicit_liked_names: list[str] = []
        implicit_disliked_names: list[str] = []

        events: list[dict[str, Any]] = []
        reactions: list[dict[str, Any]] = []

        if account_id:
            events.extend(self._memory_events.get(str(account_id), []))
            db_events, db_reactions = await asyncio.gather(
                self._fetch_db_feedback_async(account_id),
                self._fetch_message_reactions_async(account_id),
                return_exceptions=True,
            )
            if isinstance(db_events, list):
                events.extend(db_events)
            if isinstance(db_reactions, list):
                reactions.extend(db_reactions)

        for ev in events:
            base_w = float(ev.get("weight") or SIGNAL_WEIGHTS.get(str(ev.get("signal_type")), 0.0))
            decay = _time_decay_weight(ev.get("created_at"))
            w = base_w * decay

            pid = ev.get("product_id")
            if pid:
                product_scores[str(pid)] += w

            traits = ev.get("traits") or {}
            if isinstance(traits, dict):
                for trait_group, val in traits.items():
                    values = val if isinstance(val, list) else [val]
                    for item in values:
                        token = str(item).strip()
                        if token:
                            trait_weights[f"{trait_group}:{token}"] += w

        for rx in reactions:
            emoji = str(rx.get("reaction") or "").strip().lower()
            decay = _time_decay_weight(rx.get("created_at"))
            if emoji in POSITIVE_REACTIONS:
                trait_weights["engagement:positive_reaction"] += 1.5 * decay
            elif emoji in NEGATIVE_REACTIONS:
                trait_weights["engagement:negative_reaction"] -= 2.0 * decay

        # Implicit signals from conversation history and current message
        user_texts = [
            str(item.get("text") or "").strip()
            for item in (history or [])
            if item.get("role") == "user" and str(item.get("text") or "").strip()
        ]
        if current_message.strip():
            user_texts.append(current_message.strip())

        avoided_traits = extract_negative_traits_from_texts(user_texts)
        for group, vals in avoided_traits.items():
            singular = group.rstrip("s")
            for val in vals:
                trait_weights[f"{singular}:{val}"] -= 2.0

        for txt in user_texts:
            for m in _IMPLICIT_POS_RE.finditer(txt):
                implicit_liked_names.append(m.group(1).strip())
            for m in _IMPLICIT_NEG_RE.finditer(txt):
                implicit_disliked_names.append(m.group(1).strip())

        liked_ids = [pid for pid, sc in product_scores.items() if sc > 0.2]
        disliked_ids = [pid for pid, sc in product_scores.items() if sc < -0.2]

        return {
            "liked_product_ids": liked_ids,
            "disliked_product_ids": disliked_ids,
            "product_scores": dict(product_scores),
            "trait_weights": {k: round(v, 3) for k, v in trait_weights.items() if abs(v) > 0.05},
            "avoided_traits": avoided_traits,
            "implicit_liked_names": implicit_liked_names,
            "implicit_disliked_names": implicit_disliked_names,
        }

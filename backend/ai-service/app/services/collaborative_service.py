import asyncio
import logging
import math
import time
from collections import defaultdict
from typing import Any

from supabase import Client, create_client

from app.core.config import settings

logger = logging.getLogger(__name__)

_CACHE_TTL_SECONDS = 300.0


def _create_optional_client(url: str, key: str) -> Client | None:
    clean_url = (url or "").strip()
    clean_key = (key or "").strip()
    if not clean_url or not clean_key:
        return None
    try:
        return create_client(clean_url, clean_key)
    except Exception as exc:
        logger.warning("CollaborativeService failed to init Supabase client: %s", exc)
        return None


def compute_collaborative_scores(
    user_interactions: dict[str, dict[str, float]],
    seed_product_ids: list[str],
    target_user_id: str | None = None,
    max_neighbors: int = 15,
) -> dict[str, float]:
    """Compute hybrid Item-Item Co-occurrence + User-User CF scores in [0.0, 1.0].

    Args:
        user_interactions: mapping ``account_id -> {product_id: interaction_weight}``
            (e.g., purchase=2.0, wishlist=1.2).
        seed_product_ids: product IDs the target user has interacted with (orders, wishlist, likes).
        target_user_id: optional account_id of the target user (for User-User CF).
        max_neighbors: max similar users to aggregate for User-User CF.
    """
    if not user_interactions:
        return {}

    seeds = [str(pid).strip() for pid in seed_product_ids if str(pid).strip()]
    seed_set = set(seeds)

    # 1. Item-to-Item Co-Purchase / Co-Wishlist Similarity (Cosine with popularity damping)
    item_users: dict[str, dict[str, float]] = defaultdict(dict)
    for uid, items in user_interactions.items():
        for pid, weight in items.items():
            if weight > 0:
                item_users[str(pid)][str(uid)] = float(weight)

    item_norms: dict[str, float] = {
        pid: math.sqrt(sum(w * w for w in users.values()))
        for pid, users in item_users.items()
    }

    item_cf_scores: dict[str, float] = defaultdict(float)
    for seed_pid in seed_set:
        seed_users = item_users.get(seed_pid)
        seed_norm = item_norms.get(seed_pid, 0.0)
        if not seed_users or seed_norm <= 0.0:
            continue
        for cand_pid, cand_users in item_users.items():
            if cand_pid in seed_set:
                continue
            cand_norm = item_norms.get(cand_pid, 0.0)
            if cand_norm <= 0.0:
                continue
            common_users = set(seed_users.keys()) & set(cand_users.keys())
            if not common_users:
                continue
            dot = sum(seed_users[u] * cand_users[u] for u in common_users)
            sim = dot / (seed_norm * cand_norm)
            if sim > 0:
                item_cf_scores[cand_pid] = max(item_cf_scores[cand_pid], sim)

    # 2. User-to-User CF (Jaccard-weighted neighbor recommendations)
    user_cf_scores: dict[str, float] = defaultdict(float)
    target_items = (
        dict(user_interactions.get(str(target_user_id), {}))
        if target_user_id
        else {pid: 1.0 for pid in seed_set}
    )
    if target_items:
        target_keys = set(target_items.keys())
        neighbors: list[tuple[float, str]] = []
        for uid, other_items in user_interactions.items():
            if target_user_id and str(uid) == str(target_user_id):
                continue
            other_keys = set(other_items.keys())
            inter = len(target_keys & other_keys)
            if inter == 0:
                continue
            union = len(target_keys | other_keys)
            jaccard = inter / max(union, 1)
            if jaccard > 0:
                neighbors.append((jaccard, uid))

        neighbors.sort(key=lambda x: x[0], reverse=True)
        for sim, uid in neighbors[:max_neighbors]:
            for pid, w in user_interactions[uid].items():
                if pid not in seed_set and pid not in target_keys:
                    user_cf_scores[pid] += sim * min(float(w), 2.0)

    # Normalize & blend (60% Item-Item + 40% User-User)
    max_item = max(item_cf_scores.values(), default=0.0)
    max_user = max(user_cf_scores.values(), default=0.0)
    all_cands = set(item_cf_scores.keys()) | set(user_cf_scores.keys())
    blended: dict[str, float] = {}
    for pid in all_cands:
        i_norm = (item_cf_scores.get(pid, 0.0) / max_item) if max_item > 0 else 0.0
        u_norm = (user_cf_scores.get(pid, 0.0) / max_user) if max_user > 0 else 0.0
        score = 0.6 * i_norm + 0.4 * u_norm
        if score > 0.01:
            blended[pid] = round(min(score, 1.0), 4)

    return blended


class CollaborativeService:
    """Computes Item-Item and User-User collaborative filtering recommendations from orders & wishlists."""

    def __init__(self) -> None:
        self._order_supabase = _create_optional_client(
            settings.order_supabase_url,
            settings.order_supabase_key,
        )
        self._auth_supabase = _create_optional_client(
            settings.user_supabase_url or settings.auth_supabase_url,
            settings.user_supabase_key or settings.auth_supabase_key,
        )
        self._cache_interactions: dict[str, dict[str, float]] = {}
        self._cache_expires_at: float = 0.0
        self._lock = asyncio.Lock()

    def _fetch_interactions_sync(self) -> dict[str, dict[str, float]]:
        interactions: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))

        if self._order_supabase:
            try:
                resp = (
                    self._order_supabase.table("orders")
                    .select("account_id, status, order_items(product_id, quantity)")
                    .neq("status", "cancelled")
                    .order("created_at", desc=True)
                    .limit(400)
                    .execute()
                )
                for order in resp.data or []:
                    uid = str(order.get("account_id") or "").strip()
                    if not uid:
                        continue
                    for item in order.get("order_items") or []:
                        pid = str(item.get("product_id") or "").strip()
                        if pid:
                            interactions[uid][pid] = max(interactions[uid][pid], 2.0)
            except Exception as exc:
                logger.warning("CollaborativeService failed to fetch orders: %s", exc)

        if self._auth_supabase:
            try:
                resp = (
                    self._auth_supabase.table("user_wishlists")
                    .select("account_id, product_id")
                    .order("created_at", desc=True)
                    .limit(500)
                    .execute()
                )
                for row in resp.data or []:
                    uid = str(row.get("account_id") or "").strip()
                    pid = str(row.get("product_id") or "").strip()
                    if uid and pid:
                        interactions[uid][pid] = max(interactions[uid][pid], 1.2)
            except Exception as exc:
                logger.warning("CollaborativeService failed to fetch wishlists: %s", exc)

        return {uid: dict(items) for uid, items in interactions.items()}

    async def get_interactions(self, force_refresh: bool = False) -> dict[str, dict[str, float]]:
        now = time.monotonic()
        if not force_refresh and self._cache_interactions and now < self._cache_expires_at:
            return self._cache_interactions

        async with self._lock:
            now = time.monotonic()
            if not force_refresh and self._cache_interactions and now < self._cache_expires_at:
                return self._cache_interactions
            data = await asyncio.to_thread(self._fetch_interactions_sync)
            self._cache_interactions = data
            self._cache_expires_at = time.monotonic() + _CACHE_TTL_SECONDS
            return data

    async def recommend_for_user(
        self,
        seed_product_ids: list[str],
        target_user_id: str | None = None,
        top_n: int = 20,
    ) -> dict[str, float]:
        """Return {product_id: cf_score} for candidate products."""
        if not seed_product_ids and not target_user_id:
            return {}
        interactions = await self.get_interactions()
        if not interactions:
            return {}
        scores = compute_collaborative_scores(
            user_interactions=interactions,
            seed_product_ids=seed_product_ids,
            target_user_id=target_user_id,
        )
        if not scores:
            return {}
        top_items = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)[:top_n]
        return dict(top_items)

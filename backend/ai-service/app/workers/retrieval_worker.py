import asyncio
import json
import logging
from typing import Any

import httpx
from supabase import Client, create_client

from app.clients.embedding_client import EmbeddingClient
from app.clients.qdrant_client import QdrantStoreClient
from app.core.config import settings
from app.schemas.context import PipelineContext, RetrievedItem, UserPreferenceProfile
from app.workers.base import BaseWorker
from app.workers.rewrite_worker import extract_primary_category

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


def _matches_category(hit: dict[str, Any], target_category: str) -> bool:
    """Check whether a Qdrant hit belongs to the target canonical category key."""
    if not target_category:
        return True
    payload = hit.get("payload") or {}
    allowed = {"quan_dai", "quan_short"} if target_category == "quan_dai" else {target_category}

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


def _personalize_rerank(
    hits: list[dict[str, Any]],
    prefs: UserPreferenceProfile,
    explicit_override_traits: dict[str, list[str]],
    conversation_intent: str,
    active_category: str = "",
) -> list[dict[str, Any]]:
    """Boost hits matching user preferences and demote avoided traits unless explicitly requested."""
    if (
        not hits
        or conversation_intent not in ("new_search", "alternative")
        or prefs.confidence_level not in ("medium", "high")
    ):
        return hits

    explicit_lengths = set(explicit_override_traits.get("lengths") or [])
    explicit_fits = set(explicit_override_traits.get("fits") or [])
    pref_categories_cf = [c.casefold() for c in prefs.preferred_categories if c]
    pref_colors_cf = {c.casefold() for c in prefs.preferred_colors if c}
    pref_styles = set(prefs.preferred_styles)
    pref_lengths = set(prefs.preferred_lengths)
    pref_fits = set(prefs.preferred_fits)
    avoided_lengths = set(prefs.avoided_traits.get("lengths") or []) - explicit_lengths
    avoided_fits = set(prefs.avoided_traits.get("fits") or []) - explicit_fits

    rescored: list[tuple[float, int, dict[str, Any]]] = []
    for idx, hit in enumerate(hits):
        payload = hit.get("payload") or {}
        base_score = float(hit.get("score", 0.0))
        delta = 0.0

        item_length = str(payload.get("length") or "").strip()
        item_fit = str(payload.get("fit") or "").strip()
        item_styles = set(payload.get("styles") or [])
        item_cat = str(payload.get("category_name") or payload.get("category") or "").casefold()
        item_colors = {str(c).strip().casefold() for c in (payload.get("colors") or []) if c}

        if item_length and not explicit_lengths:
            if item_length in pref_lengths:
                delta += 0.18
            elif item_length in avoided_lengths:
                delta -= 0.35

        if item_fit and not explicit_fits:
            if item_fit in pref_fits:
                delta += 0.15
            elif item_fit in avoided_fits:
                delta -= 0.25

        if pref_styles and item_styles.intersection(pref_styles):
            delta += 0.15

        if active_category:
            # Khi hội thoại đang bám sát một loại sản phẩm cụ thể (vd: Áo khoác),
            # không để sở thích danh mục cũ (vd: Set bộ) kéo sản phẩm lệch loại lên trên.
            if _matches_category(hit, active_category):
                delta += 0.15
            else:
                delta -= 0.20
        elif item_cat and any(cat in item_cat or item_cat in cat for cat in pref_categories_cf):
            delta += 0.12

        if pref_colors_cf and item_colors.intersection(pref_colors_cf):
            delta += 0.10

        price = payload.get("discount_price") or payload.get("price") or payload.get("original_price")
        if prefs.price_range and price is not None:
            try:
                p_val = float(price)
                if prefs.price_range["min"] <= p_val <= prefs.price_range["max"]:
                    delta += 0.10
            except (TypeError, ValueError):
                pass

        adjusted = dict(hit)
        adjusted["score"] = max(0.0, base_score + delta)
        rescored.append((adjusted["score"], -idx, adjusted))

    rescored.sort(key=lambda entry: (entry[0], entry[1]), reverse=True)
    return [entry[2] for entry in rescored]


class RetrievalWorker(BaseWorker):
    """Embeds expanded queries in parallel, searches Qdrant, and merges via RRF."""

    def __init__(
        self,
        embedding_client: EmbeddingClient,
        qdrant_client: QdrantStoreClient,
    ) -> None:
        self.embedding_client = embedding_client
        self.qdrant_client = qdrant_client
        prod_url = settings.product_supabase_url.strip()
        prod_key = settings.product_supabase_key.strip()
        self._product_supabase: Client | None = (
            create_client(prod_url, prod_key) if prod_url and prod_key else None
        )

    def _fetch_product_media_sync(self, product_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not self._product_supabase or not product_ids:
            return {}
        try:
            resp = (
                self._product_supabase.table("products")
                .select("product_id, image_urls, original_price, discount_price")
                .in_("product_id", product_ids)
                .execute()
            )
            return {
                str(row["product_id"]): row
                for row in (resp.data or [])
                if row.get("product_id") is not None
            }
        except Exception as exc:
            logger.warning("Failed to enrich product images from product Supabase: %s", exc)
            return {}

    async def _fetch_product_media_via_service(
        self, product_ids: list[str]
    ) -> dict[str, dict[str, Any]]:
        base_url = settings.product_service_url.rstrip("/")
        if not base_url or not product_ids:
            return {}

        async def fetch_one(client: httpx.AsyncClient, pid: str) -> tuple[str, dict[str, Any] | None]:
            try:
                resp = await client.get(f"{base_url}/product-detail/{pid}")
                if resp.status_code != 200:
                    return pid, None
                data = resp.json().get("data")
                return pid, data if isinstance(data, dict) else None
            except Exception as exc:
                logger.debug("Product service lookup failed for %s: %s", pid, exc)
                return pid, None

        async with httpx.AsyncClient(timeout=4.0) as client:
            pairs = await asyncio.gather(*(fetch_one(client, pid) for pid in product_ids))
        return {pid: data for pid, data in pairs if data}

    async def _enrich_items_media(self, items: list[RetrievedItem]) -> None:
        missing_media_ids = [
            item.product_id
            for item in items
            if item.product_id and not item.image_url
        ]
        if not missing_media_ids:
            return
        media_map: dict[str, dict[str, Any]] = {}
        if self._product_supabase:
            media_map = await asyncio.to_thread(
                self._fetch_product_media_sync, missing_media_ids
            )
        else:
            media_map = await self._fetch_product_media_via_service(missing_media_ids)

        for item in items:
            row = media_map.get(str(item.product_id))
            if not row:
                continue
            if not item.image_url:
                item.image_url = _unwrap_first_image(
                    row.get("image_url") or row.get("image_urls") or row.get("images")
                )
            if item.original_price is None and row.get("original_price") is not None:
                item.original_price = row.get("original_price")
            if item.discount_price is None and row.get("discount_price") is not None:
                item.discount_price = row.get("discount_price")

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

        items: list[RetrievedItem] = []
        for hit in matched_hits:
            payload = hit["payload"]
            items.append(
                RetrievedItem(
                    id=hit["id"],
                    score=round(hit["score"], 4),
                    product_id=payload.get("product_id") or payload.get("id"),
                    product_name=payload.get("product_name") or payload.get("name") or payload.get("title"),
                    category_name=payload.get("category_name") or payload.get("category"),
                    original_price=payload.get("original_price"),
                    discount_price=payload.get("discount_price") or payload.get("price"),
                    image_url=_extract_first_image_url(payload),
                    description=payload.get("description"),
                    text=payload.get("text") or payload.get("content"),
                    payload=payload,
                )
            )

        await self._enrich_items_media(items)
        context.retrieved_items = items
        context.matched = bool(items)
        return context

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
        queries = context.rewritten_queries or (
            [context.rewritten_query] if context.rewritten_query else [context.original_message]
        )
        queries = [q for q in queries if q.strip()]
        if not queries:
            context.retrieved_items = []
            context.matched = False
            return context

        search_queries = list(queries)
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
        personalize_active = (
            context.conversation_intent in ("new_search", "alternative")
            and context.user_preferences.confidence_level in ("medium", "high")
        )
        need_wider_pool = (
            context.conversation_intent == "alternative"
            or bool(context.active_category)
            or bool(context.price_filter)
        )
        if need_wider_pool:
            per_query_limit = max(context.top_k * 4, 20)
        else:
            per_query_limit = max(
                context.top_k * 2 if personalize_active else context.top_k,
                10 if personalize_active else 5,
            )
        ranked_lists = await asyncio.gather(
            *(
                asyncio.to_thread(
                    self.qdrant_client.search,
                    query_vector=vec,
                    limit=per_query_limit,
                )
                for vec in query_vectors
            )
        )

        rrf_limit = (
            per_query_limit
            if (personalize_active or need_wider_pool)
            else max(context.top_k, 5)
        )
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

        if pinned_hits:
            context.active_product_ids = [
                str((h.get("payload") or {}).get("product_id") or (h.get("payload") or {}).get("id") or h["id"])
                for h in pinned_hits
            ]
            remaining_hits = [h for h in rrf_hits if _hit_dedup_key(h) not in pinned_keys]
            final_limit = max(context.top_k, len(pinned_hits) + 1)
            hits = (pinned_hits + remaining_hits)[:final_limit]
        elif context.conversation_intent == "alternative":
            context.active_product_ids = []
            excluded = context.excluded_product_names or context.active_product_names
            fresh_hits = (
                [h for h in rrf_hits if not _matches_active_name(h, excluded)]
                if excluded
                else list(rrf_hits)
            )
            if context.active_category:
                same_cat_fresh = [
                    h for h in fresh_hits if _matches_category(h, context.active_category)
                ]
                if same_cat_fresh:
                    hits = same_cat_fresh
                else:
                    context.category_exhausted = True
                    hits = []
            else:
                hits = fresh_hits or rrf_hits
            if context.price_filter:
                hits = [h for h in hits if _matches_price_filter(h, context.price_filter)]
            hits = hits[: context.top_k]
        else:
            context.active_product_ids = []
            if context.active_category:
                same_cat_hits = [
                    h for h in rrf_hits if _matches_category(h, context.active_category)
                ]
                if not same_cat_hits and context.active_category_label:
                    try:
                        cat_vec = await asyncio.wait_for(
                            self.embedding_client.embed_batch(
                                [f"{context.active_category_label} nữ thiết kế thanh lịch"],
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
                                h for h in cat_hits if _matches_category(h, context.active_category)
                            ]
                    except Exception as exc:
                        logger.warning("Category fallback search failed: %r", exc)
                hits = same_cat_hits
            else:
                hits = rrf_hits
            if context.price_filter:
                hits = [h for h in hits if _matches_price_filter(h, context.price_filter)]
            hits = hits[: context.top_k]

        items: list[RetrievedItem] = []
        for hit in hits:
            payload = hit["payload"]
            items.append(
                RetrievedItem(
                    id=hit["id"],
                    score=round(hit["score"], 4),
                    product_id=payload.get("product_id") or payload.get("id"),
                    product_name=payload.get("product_name") or payload.get("name") or payload.get("title"),
                    category_name=payload.get("category_name") or payload.get("category"),
                    original_price=payload.get("original_price"),
                    discount_price=payload.get("discount_price") or payload.get("price"),
                    image_url=_extract_first_image_url(payload),
                    description=payload.get("description"),
                    text=payload.get("text") or payload.get("content"),
                    payload=payload,
                )
            )

        context.retrieved_items = items
        await self._enrich_items_media(items)
        context.matched = any(item.score > 0.05 for item in items)
        return context

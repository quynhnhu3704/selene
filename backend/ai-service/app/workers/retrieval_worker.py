import asyncio
import json
import logging
import math
import re
from typing import Any
from urllib.parse import quote

import httpx
from supabase import Client, create_client

from app.clients.embedding_client import EmbeddingClient
from app.clients.qdrant_client import QdrantStoreClient
from app.core.config import settings
from app.schemas.context import PipelineContext, RetrievedItem, UserPreferenceProfile
from app.services.collaborative_service import CollaborativeService
from app.services.ranking_service import _hit_text_blob, _matches_explicit_color, dynamic_rerank
from app.workers.base import BaseWorker
from app.workers.rewrite_worker import extract_explicit_substyle, extract_primary_category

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
    r"(?<!\w)(?:quần\s*(?:dài|tây|âu|suông|ống\s*rộng|ống\s*suông|công\s*sở)|quần\s+suông)(?!\w)",
    re.IGNORECASE,
)
_HIT_SHORT_PANTS_RE = re.compile(
    r"(?<!\w)(?:quần\s*(?:short|sooc|đùi|ngắn))(?!\w)",
    re.IGNORECASE,
)
_HIT_SKIRT_RE = re.compile(r"(?<!\w)chân\s*váy(?!\w)", re.IGNORECASE)

_extract_explicit_substyle = extract_explicit_substyle


def _hit_text_blob(hit: dict[str, Any]) -> str:
    payload = hit.get("payload") or {}
    return " ".join(
        str(payload.get(k) or "")
        for k in ("product_name", "name", "title", "description", "text", "content")
    )


def _matches_substyle(hit: dict[str, Any], target_category: str, substyle: str) -> bool:
    """Check whether a Qdrant hit matches an explicit substyle (e.g. long pants vs shorts inside a set or pants)."""
    if not substyle:
        return True
    blob = _hit_text_blob(hit)
    if target_category == "quan_dai":
        if substyle == "quan_dai":
            return not _HIT_SHORT_PANTS_RE.search(blob)
        if substyle == "quan_short":
            return bool(_HIT_SHORT_PANTS_RE.search(blob))
        return True
    if target_category == "set_bo":
        if substyle == "quan_dai":
            return bool(_HIT_LONG_PANTS_RE.search(blob)) and not _HIT_SHORT_PANTS_RE.search(blob)
        if substyle == "quan_short":
            return bool(_HIT_SHORT_PANTS_RE.search(blob))
        if substyle == "chan_vay":
            return bool(_HIT_SKIRT_RE.search(blob))
    return True


def _substyle_fallback_query(active_category: str, active_category_label: str, substyle: str) -> str:
    if active_category == "set_bo":
        if substyle == "quan_dai":
            return "Set bộ thiết kế áo và quần dài ống suông"
        if substyle == "quan_short":
            return "Set bộ thiết kế áo và quần short ống rộng"
        if substyle == "chan_vay":
            return "Set bộ thiết kế áo và chân váy midi"
    if active_category == "quan_dai" and substyle == "quan_dai":
        return "Quần dài ống suông cạp cao nữ thiết kế"
    if active_category_label:
        return f"{active_category_label} nữ thiết kế thanh lịch"
    return ""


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


class RetrievalWorker(BaseWorker):
    """Embeds expanded queries in parallel, searches Qdrant, verifies live stock, and merges via RRF."""

    def __init__(
        self,
        embedding_client: EmbeddingClient,
        qdrant_client: QdrantStoreClient,
        collaborative_service: CollaborativeService | None = None,
    ) -> None:
        self.embedding_client = embedding_client
        self.qdrant_client = qdrant_client
        self.collaborative_service = collaborative_service or CollaborativeService()
        prod_url = settings.product_supabase_url.strip()
        prod_key = (
            settings.product_supabase_service_role_key.strip()
            or settings.product_supabase_key.strip()
        )
        self._product_supabase: Client | None = (
            create_client(prod_url, prod_key) if prod_url and prod_key else None
        )

    def _fetch_inventory_sync(self, product_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not self._product_supabase or not product_ids:
            return {}
        resp = (
            self._product_supabase.table("products")
            .select(
                "product_id, status, image_urls, original_price, discount_price, "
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
            context.original_message, context.active_category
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
            fresh_hits = (
                [h for h in rrf_hits if not _matches_active_name(h, excluded)]
                if excluded
                else list(rrf_hits)
            )
            had_same_cat_candidates = False
            if context.active_category:
                same_cat_fresh = [
                    h
                    for h in fresh_hits
                    if _matches_category(h, context.active_category, strict_quan_dai=strict_quan_dai)
                    and _matches_substyle(h, context.active_category, substyle)
                ]
                if not same_cat_fresh and substyle:
                    fallback_q = _substyle_fallback_query(
                        context.active_category,
                        context.active_category_label,
                        substyle,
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
                                same_cat_fresh = [
                                    h
                                    for h in sub_hits
                                    if (not excluded or not _matches_active_name(h, excluded))
                                    and _matches_category(
                                        h, context.active_category, strict_quan_dai=strict_quan_dai
                                    )
                                    and _matches_substyle(h, context.active_category, substyle)
                                ]
                        except Exception as exc:
                            logger.warning("Substyle alternative fallback search failed: %r", exc)
                if same_cat_fresh:
                    hits = same_cat_fresh
                    had_same_cat_candidates = True
                else:
                    context.category_exhausted = True
                    hits = []
            else:
                hits = fresh_hits or rrf_hits
            if context.price_filter:
                hits = [h for h in hits if _matches_price_filter(h, context.price_filter)]
            if hits:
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
                    items = await self._verify_with_color_constraint(
                        context=context,
                        hits=hits,
                        candidate_cap=candidate_cap,
                        per_query_limit=per_query_limit,
                        strict_quan_dai=strict_quan_dai,
                        substyle=substyle,
                        excluded=None,
                    )
            else:
                items = await self._verify_with_color_constraint(
                    context=context,
                    hits=hits,
                    candidate_cap=candidate_cap,
                    per_query_limit=per_query_limit,
                    strict_quan_dai=strict_quan_dai,
                    substyle=substyle,
                    excluded=None,
                )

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
        return items[: context.top_k]

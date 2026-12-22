"""Uses existing embedding, Qdrant and RRF; no additional worker or collection."""
import asyncio
from urllib.parse import quote
import httpx
import logging
from supabase import create_client
from app.core.config import settings
from app.services.outfit_composer import verified_product, compose
from app.services.styling_history import record_seen_styling_history
from app.services.styling_planner import queries_for, slots_for
from app.services.styling_rules import load_knowledge


async def fetch_inventory(worker, ids):
    client = worker._product_supabase
    if client is None and settings.product_supabase_url and settings.product_supabase_service_role_key:
        client = create_client(settings.product_supabase_url, settings.product_supabase_service_role_key)
    max_ids = 48 if client else 27
    ids = list(dict.fromkeys(ids))[:max_ids]
    if not ids:
        return {}
    if client:
        def batch():
            response = (client.table('products')
                .select('*, categories(name,status), brands(name), product_variants(variant_id,size,color,stock_quantity,status)')
                .in_('product_id', ids).execute())
            return {str(r['product_id']): r for r in response.data or []}
        return await asyncio.wait_for(asyncio.to_thread(batch), timeout=4)
    # Existing public detail endpoint filters product/category active in its model.
    # Bounded concurrency fallback; direct Supabase above is one batch query.
    semaphore = asyncio.Semaphore(6)
    async with httpx.AsyncClient(timeout=2.5) as client:
        async def one(pid):
            async with semaphore:
                response = await client.get(f'{settings.product_service_url.rstrip("/")}/product-detail/{quote(pid, safe="")}')
                if response.status_code == 404:
                    return None
                response.raise_for_status()
                row = response.json().get('data')
                if not isinstance(row, dict) or str(row.get('product_id')) != pid:
                    return None
                return {**row, 'status': 'active', 'categories': {'status':'active'},
                    'product_variants':row.get('variants') or [], 'image_urls':row.get('images') or []}
        rows = await asyncio.wait_for(asyncio.gather(*(one(pid) for pid in ids)), timeout=7)
    return {str(r['product_id']):r for r in rows if r}


async def retrieve_styling(worker, context):
    from app.workers.retrieval_worker import _rrf_merge, _matches_category, _hit_dedup_key
    plan = context.styling_plan
    if plan.question:
        return context
    try:
        pinned = list(plan.pinned_ids)
        if plan.anchor and plan.anchor.source == 'shop':
            pinned.append(plan.anchor.product_id)
        rows = await fetch_inventory(worker, pinned)
        verified = {pid:v for pid,row in rows.items() if (v := verified_product(row, plan))}
        if any(pid not in verified for pid in pinned):
            context.styling_notice = 'Món cần giữ hiện không đáp ứng trạng thái bán, màu/size hoặc tồn kho; mình chưa thể ghép bộ đúng yêu cầu.'
            return context
        if plan.anchor and plan.anchor.source == 'shop':
            plan.anchor.garment = verified[plan.anchor.product_id][2]
            if plan.action == 'create':
                bottom = next((k for s in plan.slots for k in s if k in ('chan_vay','quan_dai','quan_short')), None)
                plan.slots = slots_for(plan.anchor, plan.climate, bottom, plan.remove_outer)
                if 'áo khoác' in context.original_message.casefold() and plan.anchor.garment.garment_type != 'ao_khoac' and not plan.remove_outer and ['ao_khoac'] not in plan.slots:
                    plan.slots.append(['ao_khoac'])
        queries, slots = [], []
        for slot in plan.slots:
            tmp = plan.model_copy(update={'slots':[slot]})
            qs = queries_for(tmp)[:2]
            slots.append((slot, list(range(len(queries), len(queries)+len(qs)))))
            queries.extend(qs)
        context.rewritten_queries = queries
        context.rewritten_query = queries[0] if queries else context.original_message
        pools = []
        keep_existing_outfit = plan.action == 'explain' or plan.remove_outer
        shown_outfit_keys = set() if keep_existing_outfit else set(plan.shown_outfit_keys or [])
        shown_item_ids = set() if keep_existing_outfit else (set(plan.shown_item_ids or []) - set(pinned))
        if queries:
            vectors = await asyncio.wait_for(worker.embedding_client.embed_batch(queries, task='retrieval.query'), timeout=min(settings.embedding_timeout, 10))
            lists = await asyncio.wait_for(asyncio.gather(*(asyncio.to_thread(worker.qdrant_client.search, query_vector=v, limit=48) for v in vectors)), timeout=4)
            disliked_set = set(context.user_preferences.feedback_disliked_ids or []) - set(pinned)
            for kinds, indexes in slots:
                if len(kinds) > 1:
                    # Balance candidates across all kinds in a multi-category slot (e.g. chan_vay + quan_dai)
                    # so one category cannot crowd out the other before composition.
                    per_kind = []
                    for k in kinds:
                        strict_qd = k == 'quan_dai' and 'quan_short' not in kinds
                        k_ranked = [[h for h in lists[idx] if _matches_category(h, k, strict_quan_dai=strict_qd)] for idx in indexes]
                        k_hits = _rrf_merge(k_ranked, top_k=48, rrf_k=settings.rrf_k)
                        k_cands = [
                            _hit_dedup_key(h)
                            for h in k_hits
                            if _hit_dedup_key(h) not in plan.excluded_ids and _hit_dedup_key(h) not in disliked_set
                        ]
                        k_fresh = [pid for pid in k_cands if pid not in shown_item_ids]
                        k_seen = [pid for pid in k_cands if pid in shown_item_ids]
                        per_kind.append(list(dict.fromkeys(k_fresh + k_seen)))
                    balanced = []
                    seen_pids = set()
                    max_len = max((len(lst) for lst in per_kind), default=0)
                    for i in range(max_len):
                        for lst in per_kind:
                            if i < len(lst) and lst[i] not in seen_pids:
                                seen_pids.add(lst[i])
                                balanced.append(lst[i])
                    pools.append(balanced[:16])
                else:
                    strict_qd = kinds == ['quan_dai']
                    ranked = [[h for h in lists[idx] if any(_matches_category(h, k, strict_quan_dai=strict_qd) for k in kinds)] for idx in indexes]
                    hits = _rrf_merge(ranked, top_k=48, rrf_k=settings.rrf_k)
                    candidates = [
                        _hit_dedup_key(h)
                        for h in hits
                        if _hit_dedup_key(h) not in plan.excluded_ids and _hit_dedup_key(h) not in disliked_set
                    ]
                    # Prioritize unseen products ahead of previously shown products so later
                    # consultations surface fresh items from deeper in the Qdrant ranking.
                    fresh = [pid for pid in candidates if pid not in shown_item_ids]
                    seen = [pid for pid in candidates if pid in shown_item_ids]
                    pools.append((fresh + seen)[:16])
            candidate_ids = [pid for pool in pools for pid in pool if pid not in rows]
            rows.update(await fetch_inventory(worker, candidate_ids))
            verified.update({pid:v for pid,row in rows.items() if (v := verified_product(row, plan))})
            # Recheck roles using CURRENT metadata, not stale Qdrant labels.
            pools = [[pid for pid in pool if pid in verified and verified[pid][1].role in kinds] for pool,(kinds,_) in zip(pools,slots)]
        cf_scores: dict[str, float] = {}
        seed_ids = list(
            dict.fromkeys(
                list(context.user_preferences.purchased_product_ids or [])
                + list(context.user_preferences.feedback_liked_ids or [])
            )
        )
        if (seed_ids or context.user_id) and hasattr(worker, 'collaborative_service'):
            try:
                cf_scores = await asyncio.wait_for(
                    worker.collaborative_service.recommend_for_user(
                        seed_product_ids=seed_ids,
                        target_user_id=context.user_id,
                    ),
                    timeout=1.5,
                )
            except Exception:
                cf_scores = {}
        rules, trends = load_knowledge(settings.styling_rules_path, settings.styling_trends_path)
        context.outfits = compose(
            plan,
            pools,
            verified,
            rules,
            trends,
            limit=settings.styling_max_outfits,
            beam_width=settings.styling_beam_width,
            cf_scores=cf_scores,
            liked_ids=set(context.user_preferences.feedback_liked_ids or []),
            purchased_ids=set(context.user_preferences.purchased_product_ids or []),
            shown_outfit_keys=shown_outfit_keys,
            shown_item_ids=shown_item_ids,
        )
        if context.outfits and not keep_existing_outfit:
            new_keys, new_items = record_seen_styling_history(
                context.session_id,
                context.user_id,
                context.outfits,
            )
            plan.shown_outfit_keys = list(dict.fromkeys([*(plan.shown_outfit_keys or []), *new_keys]))[-60:]
            plan.shown_item_ids = list(dict.fromkeys([*(plan.shown_item_ids or []), *new_items]))[-120:]
        used = list(dict.fromkeys(i.product_id for o in context.outfits for i in o.items))
        context.retrieved_items = [verified[pid][0] for pid in used]
        context.matched = bool(context.outfits)
        if not context.outfits:
            if shown_outfit_keys:
                context.styling_notice = 'Selene đã gợi ý hết các bộ phối mới phù hợp trong kho cho yêu cầu này rồi ạ. Bạn có thể đổi loại trang phục, tông màu hoặc mức ngân sách để mình tìm thêm gợi ý khác nhé!'
            else:
                context.styling_notice = 'Mình chưa tìm được bộ đủ món đáp ứng yêu cầu trong các sản phẩm đã kiểm tra. Bạn có thể đổi loại món phối hoặc điều chỉnh ngân sách.'
    except Exception as exc:
        logging.getLogger(__name__).warning('Styling retrieval unavailable (%s)', type(exc).__name__)
        # Do not expose provider payloads or claim stock when verification fails.
        context.outfits = []
        context.retrieved_items = []
        context.styling_notice = 'Mình chưa xác minh được dữ liệu sản phẩm lúc này; bạn thử lại giúp mình nhé.'
    return context

"""Bounded deterministic composition over freshly verified inventory only."""
import hashlib
import math
from app.schemas.context import RetrievedItem
from app.schemas.styling import Outfit, OutfitItem
from app.services.styling_history import outfit_combo_key
from app.services.styling_planner import garment_from_text, LABELS
from app.services.styling_rules import color_matches, score_rules


def verified_product(row, plan):
    """Require a single active variant satisfying BOTH color and size."""
    from scripts.product_sync_worker import prepare
    category = row.get('categories') or {}
    if isinstance(category, list):
        category = category[0] if category else {}
    if row.get('status') != 'active' or category.get('status') != 'active':
        return None
    variants = []
    for v in row.get('product_variants') or []:
        try:
            stock = float(v.get('stock_quantity') or 0)
        except (ValueError, TypeError):
            continue
        if v.get('status') != 'active' or not math.isfinite(stock) or stock <= 0:
            continue
        if plan.size and str(v.get('size', '')).casefold() != plan.size.casefold():
            continue
        if any(color_matches(str(v.get('color') or ''), c) for c in plan.avoided_colors):
            continue
        if plan.colors and not any(color_matches(str(v.get('color') or ''), c) for c in plan.colors):
            continue
        variants.append(v)
    if not variants or not row.get('product_id'):
        return None
    raw_price = row.get('discount_price')
    if raw_price is None:
        raw_price = row.get('original_price')
    try:
        price = float(raw_price)
    except (ValueError, TypeError):
        return None
    if not math.isfinite(price) or price < 0:
        return None
    prepared = prepare({**row, 'product_variants': variants})
    if not prepared:
        return None
    _, payload = prepared
    garment = garment_from_text(payload['product_name'], payload['description'], payload['colors'])
    if garment.garment_type == 'unknown':
        garment = garment_from_text(category.get('name', ''), payload['description'], payload['colors'])
    if garment.garment_type == 'unknown':
        return None
    # Select one actual variant; do not score a hypothetical mix of available colors.
    variants.sort(key=lambda v: (not any(color_matches(str(v.get('color') or ''), c) for c in plan.prefer_colors), str(v.get('variant_id') or '')))
    v = variants[0]
    garment.colors = [str(v['color'])] if v.get('color') else []
    payload.update(product_type=garment.garment_type, verified_variants=variants)
    product = RetrievedItem(id=str(row['product_id']), product_id=str(row['product_id']), score=0,
        product_name=payload['product_name'], category_name=payload['category_name'],
        original_price=row.get('original_price'), discount_price=row.get('discount_price'),
        image_url=payload['image_url'], description=payload['description'], payload=payload)
    item = OutfitItem(product_id=product.product_id, role=garment.garment_type,
        variant_id=str(v['variant_id']) if v.get('variant_id') else None,
        color=str(v.get('color') or ''), size=str(v.get('size') or ''))
    return product, item, garment, price


def roles_valid(types, complete=True):
    if len(types) != len(set(types)):
        return False
    bottoms = sum(t in ('chan_vay','quan_dai','quan_short') for t in types)
    full = sum(t in ('dam','set_bo','quan_ao_dai') for t in types)
    if bottoms > 1 or full > 1 or (full and (bottoms or 'ao' in types)):
        return False
    return not complete or bool(full or ('ao' in types and bottoms == 1))


def compose(plan, pools, verified, rules, trends, limit=3, beam_width=24, cf_scores=None, liked_ids=None, purchased_ids=None, shown_outfit_keys=None, shown_item_ids=None):
    pinned = list(dict.fromkeys(plan.pinned_ids + ([plan.anchor.product_id] if plan.anchor and plan.anchor.source == 'shop' else [])))
    if any(pid not in verified for pid in pinned):
        return []
    pinned_set = set(pinned)
    shown_outfits = set(shown_outfit_keys or ())
    shown_items = set(shown_item_ids or ()) - pinned_set
    customer = plan.anchor.garment if plan.anchor and plan.anchor.source == 'customer' else None
    beam = [pinned]
    for pool_idx, pool in enumerate(pools):
        is_last_pool = pool_idx == len(pools) - 1
        next_beam = []
        seen_beam_combos = set()
        for chosen in beam:
            for pid in pool[:16]:
                if pid in chosen or pid in plan.excluded_ids or pid not in verified:
                    continue
                ids = chosen + [pid]
                combo_key = outfit_combo_key(ids)
                if combo_key in seen_beam_combos:
                    continue
                if is_last_pool and shown_outfits and combo_key in shown_outfits:
                    continue
                kinds = [verified[p][1].role for p in ids] + ([customer.garment_type] if customer else [])
                total = sum(verified[p][3] for p in ids)
                if not roles_valid(kinds, complete=False) or plan.budget is not None and total > plan.budget:
                    continue
                garments = [verified[p][2] for p in ids] + ([customer] if customer else [])
                score = score_rules(garments, plan, rules, trends)[0]
                if shown_items:
                    reused = sum(1 for p in ids if p in shown_items)
                    score -= .35 * reused / len(ids)
                seen_beam_combos.add(combo_key)
                next_beam.append((score, ids))
        next_beam.sort(key=lambda x: (-x[0], sum(verified[p][3] for p in x[1]), tuple(x[1])))
        slot_kinds = plan.slots[pool_idx] if pool_idx < len(plan.slots) else []
        if len(slot_kinds) > 1 and len(next_beam) > beam_width:
            by_kind = {k: [] for k in slot_kinds}
            other = []
            for entry in next_beam:
                role = verified[entry[1][-1]][1].role
                if role in by_kind:
                    by_kind[role].append(entry)
                else:
                    other.append(entry)
            balanced_beam = []
            max_k = max((len(v) for v in by_kind.values()), default=0)
            for i in range(max_k):
                for k in slot_kinds:
                    if i < len(by_kind[k]):
                        balanced_beam.append(by_kind[k][i])
            balanced_beam.extend(other)
            beam = [ids for _, ids in balanced_beam[:beam_width]]
        else:
            beam = [ids for _, ids in next_beam[:beam_width]]
    results = []
    for ids in beam:
        if not ids:  # No shop products means advice, not a fabricated purchasable outfit.
            continue
        if shown_outfits and outfit_combo_key(ids) in shown_outfits:
            continue
        garments = [verified[p][2] for p in ids] + ([customer] if customer else [])
        if not roles_valid([g.garment_type for g in garments]):
            continue
        total = sum(verified[p][3] for p in ids)
        if plan.budget is not None and total > plan.budget:
            continue
        score, rule_ids, trend_ids, reasons = score_rules(garments, plan, rules, trends)
        score += .1 if plan.budget is not None else 0
        score += .08 * sum(any(color_matches(c, pref) for pref in plan.prefer_colors for c in verified[p][2].colors) for p in ids) / len(ids)
        if cf_scores:
            score += .08 * sum(float(cf_scores.get(p, 0.0)) for p in ids) / len(ids)
        if liked_ids:
            score += .10 * sum(1 for p in ids if p in liked_ids) / len(ids)
        if purchased_ids:
            score -= .12 * sum(1 for p in ids if p in purchased_ids and p not in pinned_set) / len(ids)
        if shown_items:
            score -= .35 * sum(1 for p in ids if p in shown_items) / len(ids)
        warnings = []
        if any(not g.colors or not g.fit for g in garments):
            warnings.append('Bạn có thể chia sẻ thêm màu sắc hoặc phom dáng mong muốn để Selene tinh chỉnh gợi ý sát gu hơn nhé!')
        signature = '|'.join(sorted(ids)) + (customer.model_dump_json() if customer else '')
        results.append(Outfit(outfit_id=hashlib.sha256(signature.encode()).hexdigest()[:16],
            title=' + '.join(LABELS[g.garment_type].capitalize() for g in garments),
            occasion=plan.occasion, style=', '.join(plan.styles), anchor=plan.anchor,
            items=[verified[p][1] for p in ids], total_price=total,
            reason=' '.join(reasons[:3]) or 'Các món bổ sung đúng vai trò trong bộ trang phục.',
            rule_ids=rule_ids, trend_ids=trend_ids, score=round(score, 4), warnings=warnings))
    results.sort(key=lambda o: (-o.score, o.total_price, o.outfit_id))
    unique_results, signatures = [], set()
    for outfit in results:
        # Same roles + colors + fits is not a meaningfully different outfit.
        signature = tuple(sorted((verified[i.product_id][1].role, tuple(verified[i.product_id][2].colors), verified[i.product_id][2].fit, verified[i.product_id][2].length, tuple(verified[i.product_id][2].styles)) for i in outfit.items))
        if signature not in signatures:
            unique_results.append(outfit)
            signatures.add(signature)
    multi_slot = next((s for s in plan.slots if len(s) > 1), None)
    if multi_slot and limit >= 2:
        diverse = []
        picked_ids = set()
        # Ensure each available category in a multi-kind slot (e.g. chan_vay & quan_dai)
        # gets at least one outfit before filling remaining slots purely by score.
        for kind in multi_slot:
            match = next((o for o in unique_results if o.outfit_id not in picked_ids and any(i.role == kind for i in o.items)), None)
            if match:
                diverse.append(match)
                picked_ids.add(match.outfit_id)
                if len(diverse) >= limit:
                    break
        for outfit in unique_results:
            if len(diverse) >= limit:
                break
            if outfit.outfit_id not in picked_ids:
                diverse.append(outfit)
                picked_ids.add(outfit.outfit_id)
        diverse.sort(key=lambda o: (-o.score, o.total_price, o.outfit_id))
        return diverse
    return unique_results[:limit]

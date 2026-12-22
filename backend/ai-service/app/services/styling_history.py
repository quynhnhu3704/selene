"""Bounded TTL tracker for previously recommended outfits per session/user."""
from collections import OrderedDict
import time
from typing import Iterable

_MAX_BUCKETS = 2000
_TTL_SECONDS = 6 * 3600
_MAX_OUTFIT_KEYS = 60
_MAX_ITEM_IDS = 120

_SESSION_HISTORY: OrderedDict[str, tuple[float, list[str], list[str]]] = OrderedDict()
_USER_HISTORY: OrderedDict[str, tuple[float, list[str], list[str]]] = OrderedDict()


def outfit_combo_key(product_ids: Iterable[str]) -> str:
    """Canonical sorted combination key of shop product IDs in an outfit."""
    cleaned = sorted({str(pid).strip() for pid in product_ids if pid and str(pid).strip()})
    return '|'.join(cleaned)


def _merge_bounded(existing: Iterable[str], incoming: Iterable[str], limit: int) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for val in (*existing, *incoming):
        s = str(val).strip()
        if s and s not in seen:
            seen.add(s)
            merged.append(s)
    if len(merged) > limit:
        merged = merged[-limit:]
    return merged


def _get_bucket(
    store: OrderedDict[str, tuple[float, list[str], list[str]]],
    key: str | None,
    now: float,
) -> tuple[list[str], list[str]]:
    if not key:
        return [], []
    entry = store.get(key)
    if not entry:
        return [], []
    ts, outfit_keys, item_ids = entry
    if now - ts > _TTL_SECONDS:
        store.pop(key, None)
        return [], []
    store.move_to_end(key)
    return list(outfit_keys), list(item_ids)


def _update_bucket(
    store: OrderedDict[str, tuple[float, list[str], list[str]]],
    key: str | None,
    new_outfit_keys: Iterable[str],
    new_item_ids: Iterable[str],
    now: float,
) -> None:
    if not key:
        return
    prev_keys, prev_items = _get_bucket(store, key, now)
    merged_keys = _merge_bounded(prev_keys, new_outfit_keys, _MAX_OUTFIT_KEYS)
    merged_items = _merge_bounded(prev_items, new_item_ids, _MAX_ITEM_IDS)
    store[key] = (now, merged_keys, merged_items)
    store.move_to_end(key)
    while len(store) > _MAX_BUCKETS:
        store.popitem(last=False)


def get_seen_styling_history(
    session_id: str | None = None,
    user_id: str | None = None,
) -> tuple[list[str], list[str]]:
    """Return (shown_outfit_keys, shown_item_ids) remembered for session and/or user."""
    now = time.monotonic()
    s_keys, s_items = _get_bucket(_SESSION_HISTORY, session_id, now)
    u_keys, u_items = _get_bucket(_USER_HISTORY, user_id, now)
    return (
        _merge_bounded(u_keys, s_keys, _MAX_OUTFIT_KEYS),
        _merge_bounded(u_items, s_items, _MAX_ITEM_IDS),
    )


def record_seen_styling_history(
    session_id: str | None,
    user_id: str | None,
    outfits: Iterable,
) -> tuple[list[str], list[str]]:
    """Record newly recommended outfits and return (new_outfit_keys, new_item_ids)."""
    new_keys: list[str] = []
    new_items: list[str] = []
    for outfit in outfits:
        item_ids = [
            str(item.product_id).strip()
            for item in (getattr(outfit, 'items', None) or [])
            if getattr(item, 'product_id', None)
        ]
        key = outfit_combo_key(item_ids)
        if key:
            new_keys.append(key)
        new_items.extend(item_ids)
    if new_keys or new_items:
        now = time.monotonic()
        _update_bucket(_SESSION_HISTORY, session_id, new_keys, new_items, now)
        _update_bucket(_USER_HISTORY, user_id, new_keys, new_items, now)
    return (
        _merge_bounded((), new_keys, _MAX_OUTFIT_KEYS),
        _merge_bounded((), new_items, _MAX_ITEM_IDS),
    )


def clear_seen_styling_history() -> None:
    """Clear in-memory caches (for unit tests)."""
    _SESSION_HISTORY.clear()
    _USER_HISTORY.clear()

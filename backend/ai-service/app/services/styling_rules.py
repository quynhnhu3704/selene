"""Validated local knowledge, atomic import and deterministic soft scoring."""
import json
import logging
import os
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator
from app.schemas.styling import GarmentType, Style, Occasion

DATA = Path(__file__).resolve().parents[1] / 'data'
log = logging.getLogger(__name__)


class Rule(BaseModel):
    model_config = ConfigDict(extra='forbid')
    rule_id: str = Field(min_length=1, max_length=80)
    enabled: bool = True
    anchor_types: list[GarmentType] = Field(default_factory=list)
    complement_types: list[GarmentType] = Field(default_factory=list)
    occasion: list[Occasion] = Field(default_factory=list)
    style: list[Style] = Field(default_factory=list)
    condition: Literal['pair', 'neutral', 'accent', 'analogous', 'contrast', 'too_many_accents', 'pattern_balance', 'fit_balance', 'midi_waist', 'outer_length', 'occasion', 'style', 'hot', 'rain', 'cold', 'transition']
    weight: float = Field(ge=-1, le=1, allow_inf_nan=False)
    reason_template: str = Field(min_length=1, max_length=240)
    source: str = Field(min_length=1, max_length=300)
    version: str = Field(min_length=1, max_length=40)


class Trend(BaseModel):
    model_config = ConfigDict(extra='forbid')
    trend_id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default='', max_length=500)
    climate_context: list[Literal['hot', 'rain', 'cold', 'transition']] = Field(default_factory=list)
    year: int = Field(ge=2000, le=2100)
    applicable_occasions: list[Occasion] = Field(default_factory=list)
    applicable_styles: list[Style] = Field(default_factory=list)
    preferred_colors: list[str] = Field(default_factory=list, max_length=8)
    preferred_materials: list[str] = Field(default_factory=list, max_length=8)
    preferred_pairings: list[GarmentType] = Field(default_factory=list, max_length=3)
    weight: float = Field(default=.05, ge=0, le=.1, allow_inf_nan=False)
    valid_from: date
    valid_until: date
    source_title: str = Field(min_length=1, max_length=200)
    source_url: HttpUrl
    verified_at: date
    enabled: bool = True
    version: str = '1'

    @model_validator(mode='after')
    def dates(self):
        if self.valid_until < self.valid_from or self.verified_at > datetime.now(timezone.utc).date():
            raise ValueError('Invalid validity interval or future verification date')
        return self


def validate_dataset(data, kind):
    if not isinstance(data, list) or len(data) > 300:
        raise ValueError('Dataset must be an array of at most 300 records')
    model, key = (Rule, 'rule_id') if kind == 'rules' else (Trend, 'trend_id')
    records, ids = [], set()
    for index, row in enumerate(data):
        try:
            record = model.model_validate(row)
            rid = getattr(record, key)
            if rid in ids:
                raise ValueError(f'Duplicate ID: {rid}')
            ids.add(rid)
            records.append(record)
        except Exception as exc:
            raise ValueError(f'{kind} record {index}: {exc}') from exc
    return records


def read_dataset(path, kind):
    path = Path(path)
    if path.stat().st_size > 512_000:
        raise ValueError('Dataset exceeds 512 KB')
    return validate_dataset(json.loads(path.read_text(encoding='utf-8-sig')), kind)


def load_knowledge(rules_path='', trends_path=''):
    try:
        rules = read_dataset(rules_path or DATA / 'styling_rules.json', 'rules')
    except (OSError, ValueError):
        log.warning('Invalid styling rule file; using bundled defaults')
        rules = read_dataset(DATA / 'styling_rules.json', 'rules')
    try:
        trends = read_dataset(trends_path or DATA / 'styling_trends.json', 'trends')
    except (OSError, ValueError):
        log.warning('Invalid styling trend file; trends disabled')
        trends = []
    return rules, trends


def import_dataset(source, destination, kind, today=None):
    records = read_dataset(source, kind)  # validate everything BEFORE touching destination
    today = today or datetime.now(timezone.utc).date()
    if kind == 'trends':
        records = [r for r in records if r.valid_until >= today]
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=target.parent, suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump([r.model_dump(mode='json') for r in records], stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return len(records)


NEUTRAL = {'đen', 'trắng', 'kem', 'be', 'nude', 'nâu', 'xám', 'ghi'}
DARK = {'đen', 'nâu', 'xám', 'ghi', 'xanh navy', 'xanh đậm'}


def color_matches(color, requested):
    color = color.casefold().strip()
    requested = requested.casefold().strip()
    if requested == 'trung tính':
        return color in NEUTRAL
    if requested == 'tối':
        return color in DARK
    return color == requested


def score_rules(garments, plan, rules, trends, today=None):
    """Unknown attributes get no bonus; aesthetics never override hard checks."""
    today = today or datetime.now(timezone.utc).date()
    types = [g.garment_type for g in garments]
    colors = [c.casefold() for g in garments for c in g.colors[:1]]
    accents = [c for c in colors if c not in NEUTRAL]
    fits = {g.fit for g in garments if g.fit}
    lengths = {g.length for g in garments if g.length}
    styles = {s for g in garments for s in g.styles}
    materials = {m for g in garments if not g.material_uncertain for m in g.materials}
    score, applied, reasons = 0., [], []
    for r in rules:
        if not r.enabled or (r.occasion and plan.occasion not in r.occasion) or (r.style and not set(plan.styles).intersection(r.style)):
            continue
        pair = any(a in types and any(b in types and b != a for b in r.complement_types) for a in r.anchor_types)
        conditions = {
            'pair': pair,
            'neutral': len(colors) >= 2 and not accents,
            'accent': len(colors) >= 2 and len(accents) == 1,
            'analogous': len(colors) >= 2 and len({c.split()[0] for c in colors}) == 1,
            'contrast': len(colors) == 2 and set(colors) == {'đen', 'trắng'},
            'too_many_accents': len(set(accents)) > 2,
            'pattern_balance': {g.pattern for g in garments} == {'plain', 'patterned'},
            'fit_balance': 'om' in fits and bool(fits & {'suong', 'xoe'}),
            'midi_waist': 'midi' in lengths and any(g.garment_type == 'ao' and g.fit == 'om' for g in garments),
            'outer_length': any(g.garment_type == 'ao_khoac' and g.length == 'ngan' for g in garments) and 'dai' in lengths,
            'occasion': bool(set(r.style).intersection(styles)),
            'style': bool(set(plan.styles).intersection(styles)),
            'hot': plan.climate == 'hot' and bool(materials & {'cotton', 'linen', 'voan', 'tho'}),
            'rain': plan.climate == 'rain' and bool(lengths) and 'dai' not in lengths,
            'cold': plan.climate == 'cold' and 'ao_khoac' in types,
            'transition': plan.climate == 'transition' and 'ao_khoac' in types,
        }
        if conditions[r.condition]:
            score += r.weight
            applied.append(r.rule_id)
            reasons.append(r.reason_template)
    trend_ids, trend_score = [], 0.
    for t in trends:
        if not t.enabled or not t.valid_from <= today <= t.valid_until or t.verified_at > today:
            continue
        if t.climate_context and plan.climate not in t.climate_context:
            continue
        if t.applicable_occasions and plan.occasion not in t.applicable_occasions:
            continue
        if t.applicable_styles and not set(plan.styles).intersection(t.applicable_styles):
            continue
        if t.preferred_pairings and not set(t.preferred_pairings).issubset(types):
            continue
        if t.preferred_colors and not set(c.casefold() for c in t.preferred_colors).intersection(colors):
            continue
        if t.preferred_materials and not set(t.preferred_materials).intersection(materials):
            continue
        if not (t.preferred_pairings or t.preferred_colors or t.preferred_materials):
            continue
        if plan.colors and t.preferred_colors and not any(color_matches(c, p) for c in t.preferred_colors for p in plan.colors):
            continue
        trend_score += t.weight
        trend_ids.append(t.trend_id)
    return score + min(.1, trend_score), applied, trend_ids, list(dict.fromkeys(reasons))

"""Small, bounded contracts; client state is context, never inventory evidence."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

GarmentType = Literal['ao', 'chan_vay', 'quan_dai', 'quan_short', 'dam', 'set_bo', 'ao_khoac', 'quan_ao_dai', 'unknown']
Style = Literal['cong_so', 'nang_dong', 'nu_tinh', 'du_tiec', 'di_bien']
Occasion = Literal['cong_so', 'di_choi', 'du_tiec', 'du_lich', 'hang_ngay', '']


class Garment(BaseModel):
    model_config = ConfigDict(extra='forbid')
    garment_type: GarmentType = 'unknown'
    colors: list[str] = Field(default_factory=list, max_length=4)
    fit: Literal['om', 'xoe', 'suong', ''] = ''
    length: Literal['ngan', 'midi', 'dai', ''] = ''
    pattern: Literal['plain', 'patterned', 'unknown'] = 'unknown'
    materials: list[str] = Field(default_factory=list, max_length=4)
    material_uncertain: bool = True
    styles: list[Style] = Field(default_factory=list, max_length=5)
    formality: Literal['casual', 'formal', 'unknown'] = 'unknown'
    confidence: float = Field(default=0, ge=0, le=1)
    ambiguous: bool = False
    missing_types: list[GarmentType] = Field(default_factory=list, max_length=3)


class Anchor(BaseModel):
    source: Literal['customer', 'shop'] = 'customer'
    product_id: str | None = Field(default=None, max_length=100)
    garment: Garment = Field(default_factory=Garment)

    @model_validator(mode='after')
    def identity(self):
        if self.source == 'customer' and self.product_id is not None:
            raise ValueError('Customer garments cannot have a shop product ID')
        if self.source == 'shop' and not self.product_id:
            raise ValueError('Shop anchors require a product ID')
        return self


class OutfitItem(BaseModel):
    product_id: str = Field(min_length=1, max_length=100)
    role: GarmentType
    variant_id: str | None = None
    color: str = ''
    size: str = ''


class Outfit(BaseModel):
    outfit_id: str
    title: str
    occasion: str = ''
    style: str = ''
    anchor: Anchor | None = None
    items: list[OutfitItem] = Field(default_factory=list, max_length=3)
    total_price: float = Field(ge=0, allow_inf_nan=False)
    reason: str = ''
    rule_ids: list[str] = Field(default_factory=list)
    trend_ids: list[str] = Field(default_factory=list)
    score: float = 0
    warnings: list[str] = Field(default_factory=list)


class StylingState(BaseModel):
    version: Literal[1] = 1
    session_id: str = Field(max_length=100)
    anchor: Anchor | None = None
    outfits: list[Outfit] = Field(default_factory=list, max_length=3)
    occasion: Occasion = ''
    styles: list[Style] = Field(default_factory=list, max_length=5)
    climate: Literal['hot', 'rain', 'cold', 'transition', ''] = ''
    budget: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    colors: list[str] = Field(default_factory=list, max_length=4)
    size: str = Field(default='', max_length=20)
    pending_anchor: bool = False
    avoided_colors: list[str] = Field(default_factory=list, max_length=4)
    shown_outfit_keys: list[str] = Field(default_factory=list, max_length=60)
    shown_item_ids: list[str] = Field(default_factory=list, max_length=120)


class StylingPlan(StylingState):
    action: Literal['create', 'replace_item', 'refine', 'explain'] = 'create'
    slots: list[list[GarmentType]] = Field(default_factory=list, max_length=3)
    pinned_ids: list[str] = Field(default_factory=list, max_length=3)
    excluded_ids: list[str] = Field(default_factory=list, max_length=60)
    question: str = ''
    selected_index: int = 0
    remove_outer: bool = False
    prefer_colors: list[str] = Field(default_factory=list)

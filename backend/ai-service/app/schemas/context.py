from typing import Any, Literal

from pydantic import BaseModel, Field
from app.schemas.styling import Outfit, StylingPlan, StylingState


class RetrievedItem(BaseModel):
    """A single document/product retrieved from Qdrant."""

    id: str
    score: float
    product_id: str | None = None
    product_name: str | None = None
    category_name: str | None = None
    original_price: float | None = None
    discount_price: float | None = None
    image_url: str | None = None
    description: str | None = None
    text: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class UserPreferenceProfile(BaseModel):
    """Structured user fashion preferences aggregated from profile, orders, wishlist, searches, and memory."""

    gender: str = ""
    age_group: str = ""
    preferred_categories: list[str] = Field(default_factory=list)
    preferred_styles: list[str] = Field(default_factory=list)
    preferred_lengths: list[str] = Field(default_factory=list)
    preferred_fits: list[str] = Field(default_factory=list)
    preferred_colors: list[str] = Field(default_factory=list)
    price_range: dict[str, float] | None = None
    usual_sizes: list[str] = Field(default_factory=list)
    avoided_traits: dict[str, list[str]] = Field(default_factory=dict)
    confidence_level: Literal["empty", "low", "medium", "high"] = "empty"
    missing_dimensions: list[str] = Field(
        default_factory=lambda: ["occasion", "style", "fit_length", "color", "material", "budget"]
    )
    signal_summary: str = ""
    data_sources_used: list[str] = Field(default_factory=list)


class PipelineContext(BaseModel):
    """Shared state passed across pipeline workers."""

    original_message: str
    anchor_product_id: str | None = None
    styling_state: StylingState | None = None
    styling_plan: StylingPlan | None = None
    outfits: list[Outfit] = Field(default_factory=list)
    styling_notice: str = ''
    images: list[dict[str, str]] = Field(default_factory=list)
    rewritten_query: str = ""
    rewritten_queries: list[str] = Field(default_factory=list)
    history: list[dict[str, str]] = Field(default_factory=list)
    top_k: int = 5
    user_id: str | None = None
    session_id: str | None = None
    guest_context: dict[str, Any] = Field(default_factory=dict)
    user_memory: str = ""
    user_preferences: UserPreferenceProfile = Field(default_factory=UserPreferenceProfile)
    context_injected: bool = False
    is_vague_query: bool = False
    is_accessory_request: bool = False
    accessory_outfit_description: str = ""
    accessory_usage_context: str = ""
    explicit_override_traits: dict[str, list[str]] = Field(default_factory=dict)
    quick_replies: list[str] = Field(default_factory=list)
    conversation_intent: str = "new_search"
    clarify_topic: str = ""
    price_filter: dict[str, float] | None = None
    active_category: str = ""
    active_category_label: str = ""
    active_product_names: list[str] = Field(default_factory=list)
    active_product_ids: list[str] = Field(default_factory=list)
    excluded_product_names: list[str] = Field(default_factory=list)
    category_exhausted: bool = False
    retrieved_items: list[RetrievedItem] = Field(default_factory=list)
    matched: bool = False
    reply: str = ""
    source: str = "qdrant"
    handoff_to_staff: bool = False
    handoff_reason: str | None = None

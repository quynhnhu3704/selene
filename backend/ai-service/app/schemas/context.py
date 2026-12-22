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
    height: float | None = None
    weight: float | None = None
    body_shape: str = ""
    bust: float | None = None
    waist: float | None = None
    hip: float | None = None
    skin_tone: str = ""
    body_concerns: list[str] = Field(default_factory=list)
    profile_usual_sizes: dict[str, Any] | list[str] | None = None
    has_body_profile: bool = False
    body_profile_source: Literal["none", "profile", "session", "profile+session"] = "none"
    recommended_size: str = ""
    body_styling_guidelines: list[str] = Field(default_factory=list)
    body_profile_summary: str = ""
    preferred_categories: list[str] = Field(default_factory=list)
    preferred_styles: list[str] = Field(default_factory=list)
    preferred_lengths: list[str] = Field(default_factory=list)
    preferred_fits: list[str] = Field(default_factory=list)
    preferred_colors: list[str] = Field(default_factory=list)
    price_range: dict[str, float] | None = None
    usual_sizes: list[str] = Field(default_factory=list)
    avoided_traits: dict[str, list[str]] = Field(default_factory=dict)
    purchased_product_ids: list[str] = Field(default_factory=list)
    purchased_categories: list[str] = Field(default_factory=list)
    purchase_stats: dict[str, Any] = Field(default_factory=dict)
    feedback_liked_ids: list[str] = Field(default_factory=list)
    feedback_disliked_ids: list[str] = Field(default_factory=list)
    feedback_trait_weights: dict[str, float] = Field(default_factory=dict)
    context_signals: dict[str, Any] = Field(default_factory=dict)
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
    active_substyle: str = ""
    active_product_names: list[str] = Field(default_factory=list)
    active_product_ids: list[str] = Field(default_factory=list)
    reference_product_name: str = ""
    reference_product_profile: dict[str, Any] = Field(default_factory=dict)
    excluded_product_names: list[str] = Field(default_factory=list)
    category_exhausted: bool = False
    color_constraint_unmatched: bool = False
    must_have_constraints: list[str] = Field(default_factory=list)
    constraints_unmatched: bool = False
    retrieved_items: list[RetrievedItem] = Field(default_factory=list)
    matched: bool = False
    reply: str = ""
    source: str = "qdrant"
    handoff_to_staff: bool = False
    handoff_reason: str | None = None

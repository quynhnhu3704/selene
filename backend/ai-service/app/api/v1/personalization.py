from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.api.deps import (
    get_collaborative_service,
    get_feedback_service,
    get_user_preference_service,
)
from app.services.collaborative_service import CollaborativeService
from app.services.feedback_service import FeedbackService
from app.services.user_preference_service import UserPreferenceService

router = APIRouter(prefix="/personalization", tags=["personalization"])


class FeedbackRequest(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=128)
    signal_type: Literal["like", "dislike", "click", "add_to_cart", "purchase", "skip"]
    product_id: str | None = Field(default=None, max_length=128)
    outfit_id: str | None = Field(default=None, max_length=128)
    message_id: str | None = Field(default=None, max_length=128)
    traits: dict[str, Any] = Field(default_factory=dict)
    reason: str = Field(default="", max_length=300)


@router.post("/feedback")
async def record_feedback_endpoint(
    payload: FeedbackRequest,
    feedback_service: FeedbackService = Depends(get_feedback_service),
) -> dict[str, Any]:
    event = await feedback_service.record_feedback(
        account_id=payload.user_id,
        signal_type=payload.signal_type,
        product_id=payload.product_id,
        outfit_id=payload.outfit_id,
        message_id=payload.message_id,
        traits=payload.traits,
        reason=payload.reason,
    )
    return {
        "status": 200,
        "message": "Đã ghi nhận phản hồi cá nhân hóa.",
        "data": event,
    }


@router.get("/profile/{user_id}")
async def get_customer_profile_endpoint(
    user_id: str,
    preference_service: UserPreferenceService = Depends(get_user_preference_service),
) -> dict[str, Any]:
    profile = await preference_service.build_preferences(user_id=user_id)
    return {
        "status": 200,
        "message": "Lấy hồ sơ cá nhân hóa thành công.",
        "data": profile.model_dump(),
    }


@router.get("/recommendations/{user_id}")
async def get_personalized_recommendations_endpoint(
    user_id: str,
    limit: int = Query(default=10, ge=1, le=30),
    preference_service: UserPreferenceService = Depends(get_user_preference_service),
    collaborative_service: CollaborativeService = Depends(get_collaborative_service),
) -> dict[str, Any]:
    profile = await preference_service.build_preferences(user_id=user_id)
    seed_ids = list(
        dict.fromkeys(
            list(profile.purchased_product_ids or [])
            + list(profile.feedback_liked_ids or [])
        )
    )
    cf_scores = await collaborative_service.recommend_for_user(
        seed_product_ids=seed_ids,
        target_user_id=user_id,
        top_n=limit,
    )
    return {
        "status": 200,
        "message": "Lấy gợi ý cá nhân hóa thành công.",
        "data": {
            "user_id": user_id,
            "confidence_level": profile.confidence_level,
            "recommended_size": profile.recommended_size or None,
            "preferred_styles": profile.preferred_styles,
            "preferred_colors": profile.preferred_colors,
            "purchase_stats": profile.purchase_stats,
            "collaborative_recommendations": [
                {"product_id": pid, "cf_score": score}
                for pid, score in cf_scores.items()
            ],
        },
    }

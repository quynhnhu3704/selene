import logging
from typing import Any

from app.clients.llm_client import LLMClient
from app.clients.memory_client import MemoryClient
from app.core.prompts import SUMMARY_SYSTEM_PROMPT
from app.services.user_preference_service import (
    UserPreferenceService,
    _extract_profile_usual_sizes,
    _to_positive_float,
)

logger = logging.getLogger(__name__)


def extract_populated_profile_fields(profile_row: dict[str, Any] | None) -> list[str]:
    """Return human-readable Vietnamese labels for profile fields already populated in user_profiles."""
    if not isinstance(profile_row, dict) or not profile_row:
        return []

    fields: list[str] = []
    if _to_positive_float(profile_row.get("height")) is not None:
        fields.append("chiều cao")
    if _to_positive_float(profile_row.get("weight")) is not None:
        fields.append("cân nặng")

    has_bust = _to_positive_float(profile_row.get("bust")) is not None
    has_waist = _to_positive_float(profile_row.get("waist")) is not None
    has_hip = _to_positive_float(profile_row.get("hip")) is not None
    if has_bust and has_waist and has_hip:
        fields.append("số đo 3 vòng (ngực, eo, hông)")
    else:
        if has_bust:
            fields.append("số đo vòng ngực")
        if has_waist:
            fields.append("số đo vòng eo")
        if has_hip:
            fields.append("số đo vòng hông")

    if str(profile_row.get("body_shape") or "").strip():
        fields.append("dáng người")
    if str(profile_row.get("skin_tone") or "").strip():
        fields.append("tông da")

    raw_concerns = profile_row.get("body_concerns")
    has_concerns = (
        any(str(c).strip() for c in raw_concerns)
        if isinstance(raw_concerns, list)
        else bool(str(raw_concerns or "").strip())
    )
    if has_concerns:
        fields.append("khuyết điểm cơ thể / điểm muốn che")

    _, size_tokens = _extract_profile_usual_sizes(profile_row.get("usual_sizes"))
    if size_tokens:
        fields.append("size thường mặc")

    if str(profile_row.get("gender") or "").strip():
        fields.append("giới tính")
    if str(profile_row.get("dob") or "").strip():
        fields.append("ngày sinh / độ tuổi")

    return fields


class SummaryWorker:
    """Summarizes an ended/idle conversation and merges it with the user's prior memory."""

    def __init__(
        self,
        llm_client: LLMClient,
        memory_client: MemoryClient,
        user_preference_service: UserPreferenceService | None = None,
    ) -> None:
        self.llm_client = llm_client
        self.memory_client = memory_client
        self.user_preference_service = user_preference_service

    async def summarize_conversation(
        self,
        conversation_id: str,
        account_id: str | None = None,
        messages_override: list[dict[str, str]] | None = None,
    ) -> bool:
        if not self.memory_client.is_configured() or not self.llm_client.is_configured():
            return False

        claimed = await self.memory_client.claim_conversation_for_summary(conversation_id)
        if claimed is None:
            # Already summarizing/closed, or not tracked yet.
            if not account_id or not messages_override:
                return False
            resolved_account_id = account_id
            after_message_id = None
        else:
            resolved_account_id = account_id or str(claimed.get("account_id") or "")
            after_message_id = claimed.get("last_summarized_message_id")

        if not resolved_account_id:
            if claimed is not None:
                await self.memory_client.release_conversation_claim(conversation_id)
            return False

        try:
            if messages_override:
                new_messages = [
                    {
                        "message_id": "",
                        "role": "user" if m["role"] == "user" else "assistant",
                        "text": m["text"].strip(),
                    }
                    for m in messages_override
                    if m.get("text", "").strip()
                ]
            else:
                new_messages = await self.memory_client.get_conversation_messages(
                    conversation_id=conversation_id,
                    after_message_id=after_message_id,
                )

            if not new_messages:
                if claimed is not None:
                    await self.memory_client.mark_conversation_closed(conversation_id)
                return False

            previous_summary = await self.memory_client.get_user_memory(resolved_account_id)
            populated_profile_fields: list[str] = []
            if self.user_preference_service is not None:
                try:
                    profile_row = await self.user_preference_service.get_user_profile_row(
                        resolved_account_id
                    )
                    populated_profile_fields = extract_populated_profile_fields(profile_row)
                except Exception as exc:
                    logger.warning(
                        "Failed to fetch user profile for summary exclusion (%s): %s",
                        resolved_account_id,
                        exc,
                    )

            transcript = "\n".join(
                f"{'Khách hàng' if m['role'] == 'user' else 'Selene AI'}: {m['text']}"
                for m in new_messages
            )

            prompt_parts = []
            if populated_profile_fields:
                fields_text = ", ".join(populated_profile_fields)
                prompt_parts.append(
                    "Thông tin ĐÃ ĐƯỢC KHÁCH HÀNG CẬP NHẬT TRONG PROFILE CHÍNH THỨC "
                    "(TUYỆT ĐỐI KHÔNG đưa các thông tin này vào bản tóm tắt mới, và phải xóa/lược bỏ "
                    "khỏi bản tóm tắt cũ nếu có để tránh trùng lặp hoặc nhiễu loạn thông tin): "
                    f"{fields_text}."
                )
            if previous_summary:
                prompt_parts.append(f"Tóm tắt từ các phiên trước:\n{previous_summary}")
            prompt_parts.append(f"Nội dung cuộc trò chuyện mới:\n{transcript}")
            prompt = "\n\n".join(prompt_parts)

            new_summary = await self.llm_client.generate(
                messages=[{"role": "user", "content": prompt}],
                system_prompt=SUMMARY_SYSTEM_PROMPT,
                temperature=0.2,
                max_tokens=400,
            )

            if not new_summary:
                if claimed is not None:
                    await self.memory_client.release_conversation_claim(conversation_id)
                return False

            await self.memory_client.upsert_user_memory(
                account_id=resolved_account_id,
                summary_text=new_summary.strip(),
                last_summarized_conversation_id=conversation_id,
            )

            last_msg_id = new_messages[-1].get("message_id") or None
            if claimed is not None:
                await self.memory_client.mark_conversation_closed(
                    conversation_id=conversation_id,
                    last_summarized_message_id=last_msg_id,
                )
            logger.info(
                "Summarized conversation %s for account %s (%d new messages)",
                conversation_id,
                resolved_account_id,
                len(new_messages),
            )
            return True
        except Exception as exc:
            logger.error("SummaryWorker failed for %s: %s", conversation_id, exc)
            if claimed is not None:
                await self.memory_client.release_conversation_claim(conversation_id)
            return False

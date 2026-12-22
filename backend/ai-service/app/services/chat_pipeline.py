import asyncio
import logging

from app.clients.memory_client import MemoryClient
from app.schemas.chat import ChatRequest, ChatResponseData
from app.schemas.context import PipelineContext
from app.services.user_preference_service import UserPreferenceService
from app.workers.response_worker import ResponseWorker
from app.workers.retrieval_worker import RetrievalWorker
from app.workers.rewrite_worker import RewriteWorker

logger = logging.getLogger(__name__)

# Thời gian tối đa cho mỗi bước đọc ngữ cảnh (Supabase); quá hạn thì bỏ qua.
_CONTEXT_STEP_TIMEOUT = 8.0
# Giữ tham chiếu tới task chạy nền để không bị garbage-collect giữa chừng.
_BACKGROUND_TASKS: set[asyncio.Task] = set()


class ChatPipeline:
    """Coordinates query rewrite, Qdrant retrieval, user memory injection, and LLM response generation."""

    def __init__(
        self,
        rewrite_worker: RewriteWorker,
        retrieval_worker: RetrievalWorker,
        response_worker: ResponseWorker,
        memory_client: MemoryClient | None = None,
        user_preference_service: UserPreferenceService | None = None,
    ) -> None:
        self.rewrite_worker = rewrite_worker
        self.retrieval_worker = retrieval_worker
        self.response_worker = response_worker
        self.memory_client = memory_client
        self.user_preference_service = user_preference_service

    async def execute(self, request: ChatRequest) -> ChatResponseData:
        message_text = request.message.strip()
        images = [
            {"data": img.data, "mime_type": img.mime_type}
            for img in request.images
        ]
        if not message_text and images:
            return ChatResponseData(reply='Bạn muốn tìm mẫu tương tự hay phối đồ với trang phục trong ảnh?',
                rewritten_query='', products=[], source='image-intent',
                quick_replies=['Tìm mẫu tương tự', 'Phối đồ với trang phục trong ảnh'])

        context = PipelineContext(
            original_message=message_text,
            anchor_product_id=request.anchor_product_id,
            styling_state=request.styling_state,
            images=images,
            history=[
                {"role": item.role, "text": item.text.strip()}
                for item in request.history
            ],
            top_k=request.top_k,
            user_id=request.user_id,
            session_id=request.session_id,
            guest_context=request.guest_context.model_dump() if request.guest_context else {},
        )

        should_mark_injected = False
        memory_enabled = bool(
            self.memory_client
            and self.memory_client.is_configured()
            and request.user_id
            and request.session_id
        )
        if memory_enabled:
            try:
                state = await asyncio.wait_for(
                    self.memory_client.get_or_create_conversation_state(
                        conversation_id=request.session_id,
                        account_id=request.user_id,
                    ),
                    timeout=_CONTEXT_STEP_TIMEOUT,
                )
                if state is not None and not state.get("context_injected", False):
                    should_mark_injected = True
                    summary = await asyncio.wait_for(
                        self.memory_client.get_user_memory(request.user_id),
                        timeout=_CONTEXT_STEP_TIMEOUT,
                    )
                    if summary:
                        context.user_memory = summary
                        context.context_injected = True
            except Exception as exc:
                logger.warning("Skip loading user memory: %r", exc)
        elif (
            self.memory_client
            and self.memory_client.is_configured()
            and request.user_id
        ):
            try:
                summary = await asyncio.wait_for(
                    self.memory_client.get_user_memory(request.user_id),
                    timeout=_CONTEXT_STEP_TIMEOUT,
                )
                if summary:
                    context.user_memory = summary
                    context.context_injected = True
            except Exception as exc:
                logger.warning("Skip loading fallback user memory: %r", exc)

        if self.user_preference_service:
            try:
                context.user_preferences = await asyncio.wait_for(
                    self.user_preference_service.build_preferences(
                        user_id=request.user_id,
                        guest_context=context.guest_context,
                        existing_memory=context.user_memory,
                        history=context.history,
                        current_message=message_text,
                    ),
                    timeout=_CONTEXT_STEP_TIMEOUT,
                )
            except Exception as exc:
                logger.warning("Skip building user preferences: %r", exc)

        context = await self.rewrite_worker.run(context)
        if context.conversation_intent != 'styling':
            context.styling_state = None
        should_retrieve_order_confirm = (
            context.conversation_intent == "order_confirm"
            and context.clarify_topic != "order_add"
            and bool(context.active_product_names)
        )
        should_retrieve_compare = (
            context.conversation_intent == "compare"
            and bool(context.active_product_names)
            and bool(context.rewritten_queries)
        )
        should_retrieve = (
            not context.handoff_to_staff
            and (
                should_retrieve_order_confirm
                or should_retrieve_compare
                or context.conversation_intent
                not in ("compare", "chitchat", "order_handoff", "order_confirm", "clarify")
            )
            and not (context.is_accessory_request and not context.active_product_names)
            and not (
                context.is_vague_query
                and not context.active_category
                and not context.images
            )
        )
        if should_retrieve:
            context = await self.retrieval_worker.run(context)
        context = await self.response_worker.run(context)

        # Ghi lại trạng thái hội thoại / sở thích chạy nền, không bắt khách chờ.
        if memory_enabled or (self.memory_client and request.user_id):
            task = asyncio.create_task(
                self._persist_after_reply(
                    request=request,
                    message_text=message_text,
                    user_memory=context.user_memory,
                    memory_enabled=memory_enabled,
                    should_mark_injected=should_mark_injected,
                )
            )
            _BACKGROUND_TASKS.add(task)
            task.add_done_callback(_BACKGROUND_TASKS.discard)

        return ChatResponseData(
            outfits=context.outfits,
            styling_state=context.styling_state,
            reply=context.reply,
            rewritten_query=context.rewritten_query,
            rewritten_queries=context.rewritten_queries,
            products=context.retrieved_items,
            source=context.source,
            context_injected=context.context_injected,
            quick_replies=context.quick_replies,
            handoff_to_staff=context.handoff_to_staff,
            handoff_reason=context.handoff_reason,
        )

    async def _persist_after_reply(
        self,
        request: ChatRequest,
        message_text: str,
        user_memory: str | None,
        memory_enabled: bool,
        should_mark_injected: bool,
    ) -> None:
        try:
            if memory_enabled:
                if should_mark_injected:
                    await self.memory_client.mark_context_injected_and_touch(
                        conversation_id=request.session_id,
                        account_id=request.user_id,
                    )
                else:
                    await self.memory_client.touch_conversation(
                        conversation_id=request.session_id,
                        account_id=request.user_id,
                    )

            if (
                self.memory_client
                and self.memory_client.is_configured()
                and self.user_preference_service
                and request.user_id
                and message_text
            ):
                new_note = self.user_preference_service.extract_preference_note(message_text)
                if new_note:
                    existing = (user_memory or "").strip()
                    if not existing:
                        existing = await self.memory_client.get_user_memory(request.user_id)
                    if new_note.casefold() not in existing.casefold():
                        merged_memory = f"{existing}\nSở thích mới: {new_note}".strip()
                        await self.memory_client.upsert_user_memory(
                            account_id=request.user_id,
                            summary_text=merged_memory[:1500],
                            last_summarized_conversation_id=request.session_id,
                        )
        except Exception as exc:
            logger.warning("Background memory persist failed: %r", exc)

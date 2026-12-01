from app.clients.memory_client import MemoryClient
from app.schemas.chat import ChatRequest, ChatResponseData
from app.schemas.context import PipelineContext
from app.services.user_preference_service import UserPreferenceService
from app.workers.response_worker import ResponseWorker
from app.workers.retrieval_worker import RetrievalWorker
from app.workers.rewrite_worker import RewriteWorker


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
            message_text = "Khách hàng gửi hình ảnh trang phục và muốn tìm sản phẩm tương tự hoặc tư vấn về mẫu này."

        context = PipelineContext(
            original_message=message_text,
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
        if (
            self.memory_client
            and self.memory_client.is_configured()
            and request.user_id
            and request.session_id
        ):
            state = await self.memory_client.get_or_create_conversation_state(
                conversation_id=request.session_id,
                account_id=request.user_id,
            )
            if state is not None and not state.get("context_injected", False):
                should_mark_injected = True
                summary = await self.memory_client.get_user_memory(request.user_id)
                if summary:
                    context.user_memory = summary
                    context.context_injected = True

        if self.user_preference_service:
            context.user_preferences = await self.user_preference_service.build_preferences(
                user_id=request.user_id,
                guest_context=context.guest_context,
                existing_memory=context.user_memory,
                history=context.history,
            )

        context = await self.rewrite_worker.run(context)
        if context.conversation_intent != "compare":
            context = await self.retrieval_worker.run(context)
        context = await self.response_worker.run(context)

        if (
            self.memory_client
            and self.memory_client.is_configured()
            and request.user_id
            and request.session_id
        ):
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
                existing = (context.user_memory or "").strip()
                if not existing:
                    existing = await self.memory_client.get_user_memory(request.user_id)
                if new_note.casefold() not in existing.casefold():
                    merged_memory = f"{existing}\nSở thích mới: {new_note}".strip()
                    await self.memory_client.upsert_user_memory(
                        account_id=request.user_id,
                        summary_text=merged_memory[:1500],
                        last_summarized_conversation_id=request.session_id,
                    )

        return ChatResponseData(
            reply=context.reply,
            rewritten_query=context.rewritten_query,
            rewritten_queries=context.rewritten_queries,
            products=context.retrieved_items,
            source=context.source,
            context_injected=context.context_injected,
            quick_replies=context.quick_replies,
        )

from functools import lru_cache

from app.clients.embedding_client import EmbeddingClient
from app.clients.llm_client import LLMClient
from app.clients.memory_client import MemoryClient
from app.clients.qdrant_client import QdrantStoreClient
from app.clients.reranker_client import RerankerClient
from app.core.config import settings
from app.services.chat_pipeline import ChatPipeline
from app.services.collaborative_service import CollaborativeService
from app.services.feedback_service import FeedbackService
from app.services.idle_scanner import IdleSessionScanner
from app.services.user_preference_service import UserPreferenceService
from app.workers.response_worker import ResponseWorker
from app.workers.retrieval_worker import RetrievalWorker
from app.workers.rewrite_worker import RewriteWorker
from app.workers.summary_worker import SummaryWorker


@lru_cache(maxsize=1)
def get_qdrant_client() -> QdrantStoreClient:
    return QdrantStoreClient()


@lru_cache(maxsize=1)
def get_embedding_client() -> EmbeddingClient:
    return EmbeddingClient()


@lru_cache(maxsize=1)
def get_reranker_client() -> RerankerClient:
    return RerankerClient()


@lru_cache(maxsize=1)
def get_llm_client() -> LLMClient:
    return LLMClient()


@lru_cache(maxsize=1)
def get_rewrite_llm_client() -> LLMClient:
    return LLMClient(
        provider=settings.rewrite_llm_provider or settings.llm_provider,
        model=settings.rewrite_llm_model or settings.llm_model,
    )


@lru_cache(maxsize=1)
def get_memory_client() -> MemoryClient:
    return MemoryClient()


@lru_cache(maxsize=1)
def get_summary_llm_client() -> LLMClient:
    return LLMClient(
        provider=settings.summary_llm_provider or settings.llm_provider,
        model=settings.summary_llm_model or settings.llm_model,
    )


@lru_cache(maxsize=1)
def get_summary_worker() -> SummaryWorker:
    return SummaryWorker(
        llm_client=get_summary_llm_client(),
        memory_client=get_memory_client(),
        user_preference_service=get_user_preference_service(),
    )


@lru_cache(maxsize=1)
def get_idle_scanner() -> IdleSessionScanner:
    return IdleSessionScanner(
        memory_client=get_memory_client(),
        summary_worker=get_summary_worker(),
    )


@lru_cache(maxsize=1)
def get_feedback_service() -> FeedbackService:
    return FeedbackService()


@lru_cache(maxsize=1)
def get_collaborative_service() -> CollaborativeService:
    return CollaborativeService()


@lru_cache(maxsize=1)
def get_user_preference_service() -> UserPreferenceService:
    return UserPreferenceService(
        memory_client=get_memory_client(),
        feedback_service=get_feedback_service(),
    )


@lru_cache(maxsize=1)
def get_chat_pipeline() -> ChatPipeline:
    qdrant_client = get_qdrant_client()
    embedding_client = get_embedding_client()
    llm_client = get_llm_client()
    rewrite_llm_client = get_rewrite_llm_client()
    memory_client = get_memory_client()

    return ChatPipeline(
        rewrite_worker=RewriteWorker(llm_client=rewrite_llm_client),
        retrieval_worker=RetrievalWorker(
            embedding_client=embedding_client,
            qdrant_client=qdrant_client,
            collaborative_service=get_collaborative_service(),
            llm_client=rewrite_llm_client,
            reranker_client=get_reranker_client(),
        ),
        response_worker=ResponseWorker(llm_client=llm_client),
        memory_client=memory_client,
        user_preference_service=get_user_preference_service(),
    )

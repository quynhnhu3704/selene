from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field


class Settings(BaseSettings):
    """Application configuration loaded from environment variables."""

    app_name: str = "AI Service"
    app_version: str = "0.1.0"
    host: str = "0.0.0.0"
    port: int = 8006
    debug: bool = True

    # Qdrant
    qdrant_url: str = ""
    qdrant_api_key: str = ""
    qdrant_path: str = "./qdrant_data"
    qdrant_collection: str = "selene_products"

    # Embedding
    embedding_provider: str = "jina"  # jina | gemini | openai | ollama | local
    embedding_model: str = "jina-embeddings-v3"
    embedding_dim: int = 1024

    # LLM
    llm_provider: str = "gemini"  # gemini | openai | ollama
    llm_model: str = "gemini-3.8-flash"
    llm_temperature: float = 0.3
    llm_max_tokens: int = 1024
    llm_timeout: float = 60.0

    # Giới hạn thời gian từng bước để tổng thời gian luôn nhỏ hơn proxyTimeout của Gateway.
    # Hết thời gian thì bỏ qua bước đó (dùng heuristic / trả lời dự phòng) thay vì để Gateway trả 504.
    rewrite_llm_enabled: bool = True  # True = dùng LLM phân tích câu hỏi & trích xuất ràng buộc mở
    rewrite_timeout: float = 8.0
    embedding_timeout: float = 10.0
    reranker_enabled: bool = True
    reranker_model: str = "jina-reranker-v2-base-multilingual"
    reranker_timeout: float = 5.0
    reranker_min_score: float = 0.28
    response_timeout: float = 25.0
    llm_max_attempts: int = 1  # số lần gọi LLM/embedding tối đa khi gặp 429/503

    # Query Rewrite LLM & Retrieval
    rewrite_llm_provider: str = ""  # empty = fallback to llm_provider
    rewrite_llm_model: str = ""  # empty = fallback to llm_model
    rewrite_query_count: int = 3  # recommended 3 or 5
    rrf_k: int = 60
    styling_rules_path: str = ''
    styling_trends_path: str = ''
    styling_max_outfits: int = Field(default=3, ge=1, le=3)
    styling_beam_width: int = Field(default=24, ge=1, le=48)

    # Conversation Summary & Idle Timeout
    summary_llm_provider: str = ""  # empty = fallback to llm_provider
    summary_llm_model: str = ""  # empty = fallback to llm_model
    session_idle_timeout_minutes: int = 15
    idle_scan_interval_seconds: int = 60
    idle_scanner_enabled: bool = True

    # Provider credentials & endpoints
    jina_api_key: str = ""
    gemini_api_key: str = ""
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    ollama_base_url: str = "http://localhost:11434"

    # Supabase (chat/memory) & cross-service enrichment
    supabase_url: str = ""
    supabase_key: str = ""
    product_service_url: str = "http://127.0.0.1:8002"
    product_supabase_url: str = ""
    product_supabase_key: str = ""
    product_supabase_service_role_key: str = ''
    user_supabase_url: str = ""
    user_supabase_key: str = ""
    auth_supabase_url: str = ""
    auth_supabase_key: str = ""
    order_supabase_url: str = ""
    order_supabase_key: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()

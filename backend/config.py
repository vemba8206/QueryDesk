from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import model_validator

class Settings(BaseSettings):
    app_env: str = "development"
    app_name: str = "QueryDesk"
    supabase_url: str = ""
    supabase_anon_key: str = ""
    supabase_service_role_key: str = ""
    supabase_storage_bucket: str = "documents"
    gemini_api_key: str = ""
    gemini_embedding_model: str = "gemini-embedding-001"
    embedding_dimensions: int = 768
    chunk_size: int = 600
    chunk_overlap: int = 100
    max_chunk_size: int = 800
    embedding_batch_size: int = 32
    max_upload_size_mb: int = 25
    cors_origins: str = "http://localhost:5173"
    worker_poll_seconds: int = 5
    job_max_attempts: int = 3
    gemini_generation_model: str = 'gemini-2.5-flash'
    vector_top_k: int = 20
    keyword_top_k: int = 20
    final_top_k: int = 8
    rrf_k: int = 60
    keyword_search_enabled: bool = True
    max_context_tokens: int = 12000
    max_history_messages: int = 10
    max_answer_tokens: int = 2048
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @model_validator(mode='after')
    def validate_index_settings(self):
        if self.embedding_dimensions != 768:
            raise ValueError('Migration 001 uses vector(768); change the migration and re-index before changing EMBEDDING_DIMENSIONS')
        if not 0 <= self.chunk_overlap < self.chunk_size <= self.max_chunk_size:
            raise ValueError('Expected 0 <= CHUNK_OVERLAP < CHUNK_SIZE <= MAX_CHUNK_SIZE')
        if self.embedding_batch_size < 1:
            raise ValueError('EMBEDDING_BATCH_SIZE must be positive')
        if not (1 <= self.vector_top_k <= 100 and 1 <= self.keyword_top_k <= 100 and 1 <= self.final_top_k <= 100):
            raise ValueError('Retrieval limits must be between 1 and 100')
        if self.rrf_k < 1 or self.max_context_tokens < 1 or self.max_history_messages < 0:
            raise ValueError('Invalid retrieval or context settings')
        return self

    def missing(self) -> list[str]:
        return [name for name in ("supabase_url", "supabase_anon_key", "supabase_service_role_key", "gemini_api_key") if not getattr(self, name)]

settings = Settings()

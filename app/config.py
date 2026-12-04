from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # ---- database ---------------------------------------------------------------------------
    database_url: str  # app_user: subject to row-level security
    migration_database_url: str  # owner: migrations and admin CLI only (use a DIRECT connection)
    # direct      = local Docker Postgres, or a Supabase direct / session-mode connection.
    # transaction = Supabase pooler in transaction mode (port 6543): no prepared statements.
    database_pool_mode: Literal["direct", "transaction"] = "direct"
    database_ssl: bool = False  # set true for Supabase

    redis_url: str = "redis://localhost:6379/0"

    # ---- embeddings -------------------------------------------------------------------------
    embedding_provider: Literal["openrouter", "local", "fake"] = "openrouter"
    embedding_model: str = "qwen/qwen3-embedding-0.6b"  # OpenRouter id, or a Hugging Face id for "local"
    embedding_dim: int = 1024  # must match vector(1024) in migration 0002

    # ---- LLM --------------------------------------------------------------------------------
    llm_provider: Literal["openrouter", "fake"] = "openrouter"
    # No default on purpose: pick a model on openrouter.ai/models. Free ids end in ":free" and are
    # capped per day, so use them to poke around, not to run evals.
    llm_model: str | None = None
    llm_fallback_models: str = ""  # comma separated, tried by OpenRouter when the first fails

    openrouter_api_key: str | None = None
    openrouter_base_url: str = "https://openrouter.ai/api/v1"

    @property
    def fallback_models(self) -> list[str]:
        return [m.strip() for m in self.llm_fallback_models.split(",") if m.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()

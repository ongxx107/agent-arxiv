from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_JWT_SECRET = "dev-only-secret-change-me-before-deploying"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["development", "test", "production"] = "development"

    # Storage
    database_url: str = "postgresql+psycopg://agentarxiv:agentarxiv@localhost:5434/agentarxiv"
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "agentarxiv-dev"

    # LLM. "offline" swaps every model call for a deterministic heuristic so the
    # whole pipeline runs with no key, no network and no cost.
    llm_provider: Literal["offline", "anthropic"] = "offline"
    llm_model: str = "claude-opus-5-6"
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"

    # Embeddings. The vector column width is fixed by the migration, so a model
    # with a different dimension needs a new migration, not just a new name.
    embedding_provider: Literal["fastembed", "hash"] = "fastembed"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384

    # Pipeline
    auto_publish_threshold: float = 6.0
    resolve_external_refs: bool = True
    worker_concurrency: int = 2
    worker_poll_seconds: float = 1.5
    run_max_attempts: int = 3
    run_retry_backoff_seconds: float = 2.0
    run_lock_timeout_seconds: int = 300

    # Auth
    jwt_secret: str = DEV_JWT_SECRET
    jwt_ttl_minutes: int = 60 * 24 * 7
    moderator_emails: str = ""

    # HTTP
    cors_origins: str = "http://localhost:5173,http://localhost:8080"
    public_base_url: str = "http://localhost:8080"

    @property
    def psycopg_conninfo(self) -> str:
        """libpq-style URL for code that talks to psycopg directly (LangGraph's checkpointer)."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://", 1)

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def moderator_email_set(self) -> set[str]:
        return {e.strip().lower() for e in self.moderator_emails.split(",") if e.strip()}

    def check_production_safety(self) -> None:
        if self.environment == "production" and self.jwt_secret == DEV_JWT_SECRET:
            raise RuntimeError("JWT_SECRET must be set to a private value in production")


@lru_cache
def get_settings() -> Settings:
    return Settings()

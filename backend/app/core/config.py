"""All settings, read from the environment. Nothing else in the code base reads environment variables."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ProviderName = Literal["gemini", "nvidia", "mock"]
DEV_JWT_SECRET = "dev-only-secret-change-me-dev-only-secret"  # noqa: S105


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore", env_ignore_empty=True)

    environment: Literal["development", "test", "production"] = "development"
    demo_mode: bool = True
    log_level: str = "INFO"
    cors_origins: str = "http://localhost:5173,http://localhost:8080"

    database_url: str = "postgresql+psycopg://opspilot:opspilot@localhost:5432/opspilot"
    redis_url: str = "redis://localhost:6379/0"

    # Authentication
    jwt_secret: SecretStr = SecretStr(DEV_JWT_SECRET)
    access_token_minutes: int = 30
    refresh_token_days: int = 7
    cookie_secure: bool = False
    seed_password: SecretStr | None = None
    admin_email: str | None = None
    login_rate_limit: int = 10
    api_rate_limit: int = 600
    trusted_proxy_count: int = 0

    # LLM
    llm_provider: ProviderName = "mock"
    llm_fallback_provider: ProviderName | Literal["none"] = "mock"
    llm_max_retries: int = 4
    llm_backoff_base_seconds: float = 2.0
    llm_backoff_max_seconds: float = 60.0
    llm_timeout_seconds: float = 90.0
    llm_free_models_only: bool = True
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_free_models: str = (
        "gemini-3.8-flash,gemini-3.6-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-2.5-flash-lite"
    )
    gemini_thinking_level: Literal["low", "medium", "high"] = "low"
    nvidia_api_key: SecretStr | None = None
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"
    nvidia_model: str = "nvidia/nemotron-3-super-120b-a12b"
    nvidia_native_tools: Literal["auto", "always", "never"] = "auto"

    # Embeddings and RAG
    embedding_backend: Literal["sentence-transformers", "hashing"] = "sentence-transformers"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dimension: int = 384
    embedding_query_prefix: str = "Represent this sentence for searching relevant passages: "
    rag_min_similarity: float = 0.58
    max_upload_mb: int = 15

    # Workflow limits
    agent_max_steps: int = 6
    max_investigation_rounds: int = 2
    max_remediation_attempts: int = 2
    node_timeout_seconds: float = 300.0
    workflow_timeout_seconds: float = 1800.0
    max_concurrent_workflows: int = 4
    lease_seconds: int = 45
    approval_ttl_minutes: int = 60
    approval_require_separation: bool = True
    verification_checks: int = 4
    verification_interval_seconds: float = 6.0

    # Integrations
    lab_url: str = "http://localhost:8100"
    lab_token: SecretStr = SecretStr("demo-lab-token")
    jira_base_url: str | None = None
    jira_email: str | None = None
    jira_api_token: SecretStr | None = None
    jira_project_key: str | None = None
    loki_url: str | None = None
    prometheus_url: str | None = None
    prometheus_queries: dict[str, str] | None = None
    kubernetes_api_url: str | None = None
    kubernetes_token: SecretStr | None = None
    kubernetes_namespace: str = "default"
    kubernetes_ca_file: str | None = None

    # Running a project's code. Without the two sandbox settings, bug tickets can be written but not worked on.
    sandbox_url: str | None = None
    sandbox_token: SecretStr | None = None
    sandbox_wait_seconds: float = 280.0
    github_token: SecretStr | None = None
    max_reproduction_attempts: int = 3
    max_fix_attempts: int = 3

    otel_exporter_otlp_endpoint: str | None = None
    service_name: str = Field(default="opspilot-api")

    @field_validator("nvidia_base_url", "lab_url", "sandbox_url")
    @classmethod
    def _strip_slash(cls, v: str | None) -> str | None:
        return v.rstrip("/") if v else v

    @model_validator(mode="after")
    def _production_is_strict(self) -> Settings:
        secret = self.jwt_secret.get_secret_value()
        if self.environment == "production":
            if secret == DEV_JWT_SECRET or len(secret) < 32:
                raise ValueError(
                    "JWT_SECRET must be set to a random value of at least 32 characters in production"
                )
            if not self.cookie_secure:
                raise ValueError("COOKIE_SECURE must be true in production")
        return self

    @property
    def free_gemini_models(self) -> set[str]:
        return {m.strip() for m in self.gemini_free_models.split(",") if m.strip()}

    @property
    def psycopg_dsn(self) -> str:
        return self.database_url.replace("postgresql+psycopg://", "postgresql://")


@lru_cache
def get_settings() -> Settings:
    return Settings()

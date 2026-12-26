from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,
    )

    app_name: str = "Trastienda"
    app_env: Literal["local", "test", "staging", "prod"] = "local"
    log_level: str = "INFO"

    # Postgres. The app connects with an owner role and switches to the restricted
    # `trastienda_app` role inside every tenant transaction (see app/db/session.py).
    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/trastienda"

    # Signs the panel's session cookie. Must be long and random outside local.
    session_secret: SecretStr = SecretStr("dev-only-change-me")

    # LLM gateway: providers in order of preference.
    llm_providers: str = "gemini,ollama"
    llm_max_retries: int = 2
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-haiku-5-5"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2"

    # Langfuse (optional: without keys, tracing is a no-op).
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str = "https://cloud.langfuse.com"

    # Base URL of the simulated ERPs (apps/erp-mcp); tenant configs reference it.
    erp_base_url: str = "http://localhost:8100"

    # WhatsApp Cloud API (Meta Graph API). Check the current version in Meta's docs.
    whatsapp_graph_url: str = "https://graph.facebook.com/v21.0"

    # Max size for an uploaded photo/PDF, in bytes.
    max_attachment_bytes: int = 8 * 1024 * 1024

    @property
    def is_production(self) -> bool:
        return self.app_env in {"staging", "prod"}


@lru_cache
def get_settings() -> Settings:
    return Settings()

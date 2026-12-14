from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    hrdb_owner_dsn: str = "postgresql://apple@localhost:5432/hrdb"
    hrdb_agent_dsn: str = "postgresql://sql_agent:agent_dev_pw@localhost:5432/hrdb"

    llm_provider: str = "ollama"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    ollama_model: str = "qwen2.5-coder:3b"

    max_rows: int = 1000
    statement_timeout_ms: int = 10_000


settings = Settings()

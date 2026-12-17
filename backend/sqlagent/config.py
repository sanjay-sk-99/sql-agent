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

    # Comma-separated. Local dev talks to Vite's default port; a deployment
    # adds its frontend's real origin via the FRONTEND_ORIGINS env var.
    frontend_origins: str = "http://localhost:5173"

    @property
    def frontend_origin_list(self) -> list[str]:
        return [o.strip() for o in self.frontend_origins.split(",") if o.strip()]


settings = Settings()

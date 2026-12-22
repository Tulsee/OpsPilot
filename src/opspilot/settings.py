"""Runtime settings, validated at startup. No secrets are ever passed to the model."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LOOPBACK = {"127.0.0.1", "localhost", "::1"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "local"
    app_host: str = "127.0.0.1"
    app_port: int = Field(8000, ge=1, le=65535)
    api_token: SecretStr | None = None
    database_url: str = "sqlite:///./var/opspilot.db"
    checkpoint_db: Path = Path("./var/checkpoints.db")
    config_dir: Path = Path("./configs")
    data_root: Path = Path("./data")
    knowledge_dir: Path = Path("./knowledge")
    index_dir: Path = Path("./var/index")
    results_file: Path = Path("./evaluation/results/summary.json")
    frontend_dir: Path = Path("./frontend/dist")
    model_dir: Path = Path("./artifacts/models")
    qdrant_url: str | None = None
    prometheus_url: str | None = None
    llm_enabled: bool = True
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen3.5:0.8b"
    llm_context_tokens: int = Field(4096, ge=1024, le=32768)
    llm_timeout_seconds: float = Field(60, gt=0, le=600)
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_device: str = "cpu"
    max_active_investigations: int = Field(1, ge=1, le=1)
    max_queued_investigations: int = Field(10, ge=1, le=100)
    max_tool_calls: int = Field(12, ge=5, le=50)
    max_agent_rounds: int = Field(2, ge=0, le=5)
    max_llm_calls: int = Field(5, ge=0, le=20)
    investigation_timeout_seconds: float = Field(180, gt=0, le=3600)
    telemetry_retention_days: int = Field(7, ge=1)
    allow_mutating_tools: bool = False

    @property
    def knowledge_sources(self) -> list[Path]:
        """Reviewed documents plus postmortems published by this installation."""
        return [self.knowledge_dir, self.data_root / "postmortems"]

    @model_validator(mode="after")
    def _safe(self) -> Settings:
        if self.allow_mutating_tools:
            raise ValueError("ALLOW_MUTATING_TOOLS is not supported: OpsPilot is read-only")
        if self.app_host not in LOOPBACK and not self.api_token:
            raise ValueError("API_TOKEN is required when APP_HOST is not a loopback address")
        return self

"""Application configuration.

All settings come from environment variables (or a local ``.env`` file).
Nothing here requires a paid service: every integration is optional and the
app degrades gracefully when a key is missing.
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _split_csv(value: str | list[str] | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [v.strip() for v in value if v and v.strip()]
    return [v.strip() for v in value.replace("\n", ",").split(",") if v.strip()]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ------------------------------------------------------------------ app
    app_name: str = "CI AutoFix Agent"
    environment: Literal["development", "production", "test"] = "development"
    app_api_key: str = Field(default="", description="Shared key the dashboard sends as X-API-Key")
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    log_level: str = "INFO"

    # ------------------------------------------------------------- database
    database_url: str = "sqlite+aiosqlite:///./autofix.db"
    # Optional separate URL for the LangGraph checkpointer. Neon's *direct*
    # (non-pooled) URL is recommended here; falls back to DATABASE_URL.
    checkpoint_database_url: str = ""

    # ---------------------------------------------------------------- queue
    upstash_redis_rest_url: str = ""
    upstash_redis_rest_token: str = ""
    worker_token: str = Field(default="", description="Bearer token for /api/worker/drain")

    # ------------------------------------------------------------------ LLM
    # Comma separated list. Keys are tried in order; when one is rate limited
    # or failing, the next one is used. OpenRouter is the last resort.
    gemini_api_keys: str = ""
    gemini_api_key: str = ""  # single-key convenience alias
    gemini_model: str = "gemini-3.5-flash"
    gemini_lite_model: str = "gemini-3.5-flash-lite"
    # Extra Gemini models tried (per key) if the primary model id is unavailable.
    gemini_fallback_models: str = "gemini-3.1-flash-lite,gemini-2.5-flash"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"

    openrouter_api_keys: str = ""
    openrouter_api_key: str = ""
    openrouter_models: str = "openrouter/free"
    openrouter_lite_models: str = "openrouter/free"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"

    llm_timeout_seconds: float = 60.0
    llm_temperature: float = 0.2
    llm_max_output_tokens: int = 8192
    circuit_failure_threshold: int = 3
    circuit_cooldown_seconds: int = 60
    rate_limit_cooldown_seconds: int = 65
    daily_quota_cooldown_seconds: int = 3600

    # --------------------------------------------------------------- GitHub
    github_read_token: str = ""
    github_write_token: str = ""
    github_webhook_secret: str = ""
    github_api_url: str = "https://api.github.com"
    allowed_repos: str = Field(default="", description="Optional allow-list: owner/repo,owner/repo2")
    pr_branch_prefix: str = "autofix/incident-"
    max_repo_download_mb: int = 60

    # -------------------------------------------------------------- sandbox
    sandbox_backend: Literal["auto", "docker", "github_actions", "local_trusted", "disabled"] = "auto"
    sandbox_image_python: str = "python:3.12-slim"
    sandbox_image_node: str = "node:22-slim"
    sandbox_memory: str = "768m"
    sandbox_cpus: str = "1.0"
    sandbox_pids_limit: int = 256
    sandbox_install_timeout: int = 240
    sandbox_test_timeout: int = 300
    # GitHub Actions sandbox (works on Vercel: tests run on GitHub's ephemeral runners)
    sandbox_github_repo: str = Field(default="", description="owner/repo hosting autofix-sandbox.yml")
    sandbox_github_workflow: str = "autofix-sandbox.yml"
    sandbox_github_ref: str = "main"
    sandbox_github_token: str = ""
    sandbox_poll_window_seconds: int = 40
    sandbox_max_wait_seconds: int = 900
    allow_local_trusted_sandbox: bool = False

    # ---------------------------------------------------------------- agent
    max_attempts: int = 3
    max_investigation_steps: int = 10
    run_budget_seconds: int = 240
    max_log_chars: int = 200_000
    graph_recursion_limit: int = 80

    # -------------------------------------------------------- observability
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"

    @field_validator("database_url", "checkpoint_database_url")
    @classmethod
    def _normalise_db_url(cls, v: str) -> str:
        # Neon / Heroku style URLs -> SQLAlchemy psycopg3 driver
        if v.startswith("postgres://"):
            v = "postgresql://" + v[len("postgres://"):]
        return v

    # --------------------------------------------------------------- derived
    @property
    def gemini_keys(self) -> list[str]:
        keys = _split_csv(self.gemini_api_keys)
        single = self.gemini_api_key.strip()
        if single and single not in keys:
            keys.append(single)
        # Also accept GEMINI_API_KEY_1 ... GEMINI_API_KEY_10 for dashboards
        # (like Vercel's) where one value per variable is easier to manage.
        for i in range(1, 11):
            k = os.environ.get(f"GEMINI_API_KEY_{i}", "").strip()
            if k and k not in keys:
                keys.append(k)
        return keys

    @property
    def openrouter_keys(self) -> list[str]:
        keys = _split_csv(self.openrouter_api_keys)
        single = self.openrouter_api_key.strip()
        if single and single not in keys:
            keys.append(single)
        return keys

    @property
    def gemini_models_primary(self) -> list[str]:
        return [self.gemini_model, *[m for m in _split_csv(self.gemini_fallback_models) if m != self.gemini_model]]

    @property
    def gemini_models_lite(self) -> list[str]:
        return [self.gemini_lite_model, *[m for m in _split_csv(self.gemini_fallback_models) if m != self.gemini_lite_model]]

    @property
    def openrouter_models_primary(self) -> list[str]:
        return _split_csv(self.openrouter_models)

    @property
    def openrouter_models_lite(self) -> list[str]:
        return _split_csv(self.openrouter_lite_models)

    @property
    def cors_origin_list(self) -> list[str]:
        return _split_csv(self.cors_origins)

    @property
    def allowed_repo_list(self) -> list[str]:
        return [r.lower() for r in _split_csv(self.allowed_repos)]

    @property
    def sqlalchemy_url(self) -> str:
        url = self.database_url
        if url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
        return url

    @property
    def checkpoint_url(self) -> str:
        url = self.checkpoint_database_url or self.database_url
        if url.startswith("postgresql+psycopg://"):
            url = "postgresql://" + url[len("postgresql+psycopg://"):]
        return url

    @property
    def uses_postgres(self) -> bool:
        return self.checkpoint_url.startswith("postgresql://")

    @property
    def is_serverless(self) -> bool:
        return bool(os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))

    @property
    def langfuse_enabled(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()

"""Application configuration: `.env` loading (no secrets committed — spec FR-031, N2) plus
the allowlist YAML loaded into the `policy/models.py` config shape."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from cua.policy.models import AllowlistConfig


class Settings(BaseSettings):
    """Loaded from environment variables and `.env` (see `.env.example`)."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    gemini_api_key: str | None = Field(default=None, validation_alias="GEMINI_API_KEY")
    groq_api_key: str | None = Field(default=None, validation_alias="GROQ_API_KEY")
    """Beyond-assignment-scope (see research.md "LLM provider fallback"): absence means no
    fallback is configured — `cua discover` still works Gemini-only, exactly like
    `gemini_api_key`'s existing absence behavior, never a crash."""
    allowlist_config_path: Path = Field(
        default=Path("config/allowlist.yaml"), validation_alias="CUA_ALLOWLIST_CONFIG_PATH"
    )

    def load_allowlist(self) -> AllowlistConfig:
        """Load the policy allowlist from `allowlist_config_path`. A missing file is an
        empty (default-deny) allowlist, never an error — an unconfigured system permits
        nothing, per FR-002 ("the agent must never act outside the allowlist")."""
        if not self.allowlist_config_path.is_file():
            return AllowlistConfig(entries=[])
        raw = yaml.safe_load(self.allowlist_config_path.read_text(encoding="utf-8")) or {}
        return AllowlistConfig.model_validate(raw)


def get_settings() -> Settings:
    return Settings()

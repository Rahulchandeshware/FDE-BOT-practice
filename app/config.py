"""Typed application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    """Immutable runtime configuration for the Samadhan service."""

    masai_api_key: str
    masai_base_url: str
    openrouter_api_key: str
    openrouter_model: str
    openrouter_base_url: str
    request_timeout_seconds: float = 26.0
    max_tool_rounds: int = 8
    max_history_turns: int = 20
    conversation_ttl_seconds: int = 3600

    @classmethod
    def from_env(cls) -> Settings:
        load_dotenv()
        return cls(
            masai_api_key=os.getenv("MASAI_API_KEY", "").strip(),
            masai_base_url=os.getenv("MASAI_BASE_URL", "https://fde.iasam.dev/v1").strip(),
            openrouter_api_key=os.getenv("OPENROUTER_API_KEY", "").strip(),
            openrouter_model=os.getenv("OPENROUTER_MODEL", "").strip(),
            openrouter_base_url=os.getenv(
                "OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"
            ).strip(),
        )

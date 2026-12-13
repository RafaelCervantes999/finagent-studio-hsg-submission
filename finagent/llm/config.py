"""Configuration for the FinAgent Studio LLM gateway.

Reads settings from the project's .env file and from environment variables,
validates them with Pydantic, and keeps the API key hidden when printed.
This module makes no network calls.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ENV_FILE = PROJECT_ROOT / ".env"
# The only model our university OpenRouter key may use (verified with GET /api/v1/models/user, December 2026): the
# organization's guardrail blocks every other model, DeepSeek V4 Pro included (HTTP 404 "Model blocked by
# guardrail"). 1,048,576-token context, 384,000 output tokens. No fallback by default: no second model is
# permitted; set FINAGENT_FALLBACK_MODEL when the key allows one.
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash-1017"
DEFAULT_FALLBACK_MODEL: str | None = None
DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"
# Output tokens: the provider limit both default models accept. Reasoning tokens count against max_tokens.
MODEL_MAX_OUTPUT_TOKENS = 384_000
DEFAULT_MAX_TOKENS = 131_072      # every call; long replies continue (see gateway) instead of being cut off

# Environment variable name -> LLMConfig field name
ENV_TO_FIELD = {
    "OPENROUTER_API_KEY": "api_key",
    "FINAGENT_MODEL": "model",
    "FINAGENT_FALLBACK_MODEL": "fallback_model",
    "FINAGENT_LLM_MODE": "mode",
    "FINAGENT_MAX_TOKENS": "max_tokens",
    "FINAGENT_TIMEOUT_SECONDS": "timeout_seconds",
}

LLMMode = Literal["live", "record", "replay"]


class ConfigError(RuntimeError):
    """Raised when the LLM configuration is missing or invalid."""


class LLMConfig(BaseModel):
    """Validated settings shared by every agent's LLM calls."""

    model_config = ConfigDict(frozen=True)

    api_key: SecretStr | None = None
    model: str = DEFAULT_MODEL
    fallback_model: str | None = DEFAULT_FALLBACK_MODEL
    base_url: str = DEFAULT_BASE_URL
    mode: LLMMode = "live"
    max_tokens: int = Field(default=DEFAULT_MAX_TOKENS, ge=256, le=MODEL_MAX_OUTPUT_TOKENS)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    # Replies are streamed: the timeout is the longest silence allowed between two chunks, not the whole reply,
    # so a long generation is never cut off by it. Non-streaming clients wait this long for the whole reply.
    timeout_seconds: float = Field(default=600.0, gt=0)
    max_retries: int = Field(default=5, ge=0, le=8)
    stream: bool = True

    def require_api_key(self) -> str:
        """Return the key for a live call, or fail with a clear message."""
        if self.api_key is None or not self.api_key.get_secret_value().strip():
            raise ConfigError(
                "OPENROUTER_API_KEY is missing. Copy .env.example to .env and add your key."
            )
        return self.api_key.get_secret_value()


def load_config(env_file: Path | None = None) -> LLMConfig:
    """Build an LLMConfig from the .env file plus environment variables.

    Non-empty environment variables take precedence over the file.
    Reading the file never modifies os.environ.
    """
    path = Path(env_file) if env_file is not None else DEFAULT_ENV_FILE
    raw: dict[str, str] = {}
    if path.exists():
        for name, value in dotenv_values(path).items():
            if value is not None:
                raw[name] = value
    for name in ENV_TO_FIELD:
        value = os.environ.get(name)
        if value:
            raw[name] = value

    data: dict[str, str] = {}
    for env_name, field in ENV_TO_FIELD.items():
        value = raw.get(env_name, "").strip()
        if value:
            data[field] = value

    if str(data.get("fallback_model", "")).lower() in ("none", "off"):
        data["fallback_model"] = None          # FINAGENT_FALLBACK_MODEL=none turns the fallback off
    try:
        return LLMConfig(**data)
    except ValidationError as exc:
        # Report field names and reasons only, never the input values,
        # so a key can never leak into an error message.
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
        )
        raise ConfigError(f"Invalid FinAgent LLM configuration: {problems}") from exc
    
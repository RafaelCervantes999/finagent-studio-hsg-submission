"""Tests for finagent.llm.config. No network calls are made."""
from pathlib import Path

import pytest
from pydantic import ValidationError

from finagent.llm.config import (
    DEFAULT_ENV_FILE,
    DEFAULT_FALLBACK_MODEL,
    DEFAULT_MAX_TOKENS,
    DEFAULT_MODEL,
    MODEL_MAX_OUTPUT_TOKENS,
    ENV_TO_FIELD,
    ConfigError,
    load_config,
)

FAKE_KEY = "test-key-123-not-real"


@pytest.fixture
def no_env(monkeypatch, tmp_path):
    """Clear FinAgent variables from the environment; return a path to a missing .env."""
    for name in ENV_TO_FIELD:
        monkeypatch.delenv(name, raising=False)
    return tmp_path / "does-not-exist.env"


def write_env(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "test.env"
    path.write_text(text)
    return path


def test_defaults_when_nothing_is_set(no_env):
    cfg = load_config(no_env)
    assert cfg.model == DEFAULT_MODEL
    assert cfg.mode == "live"
    assert cfg.max_tokens == DEFAULT_MAX_TOKENS == 131_072
    assert cfg.api_key is None
    assert (cfg.model, cfg.fallback_model) == ("deepseek/deepseek-v4.1-flash-1017", None)   # what the key permits
    assert (cfg.timeout_seconds, cfg.max_retries, cfg.stream) == (600.0, 5, True)


def test_reads_values_from_env_file(no_env, tmp_path):
    path = write_env(
        tmp_path,
        f"OPENROUTER_API_KEY={FAKE_KEY}\n"
        "FINAGENT_LLM_MODE=replay\n"
        "FINAGENT_MAX_TOKENS=4000\n"
        "FINAGENT_FALLBACK_MODEL=\n",
    )
    cfg = load_config(path)
    assert cfg.require_api_key() == FAKE_KEY
    assert cfg.mode == "replay"
    assert cfg.max_tokens == 4000
    assert cfg.fallback_model == DEFAULT_FALLBACK_MODEL          # empty: the default fallback


def test_the_fallback_can_be_turned_off_and_the_output_limit_is_the_providers(no_env, tmp_path):
    cfg = load_config(write_env(tmp_path, "FINAGENT_FALLBACK_MODEL=none\nFINAGENT_MAX_TOKENS=384000\n"))
    assert cfg.fallback_model is None and cfg.max_tokens == MODEL_MAX_OUTPUT_TOKENS
    with pytest.raises(ConfigError, match="max_tokens"):
        load_config(write_env(tmp_path, "FINAGENT_MAX_TOKENS=400000\n"))


def test_environment_variable_overrides_file(no_env, tmp_path, monkeypatch):
    path = write_env(tmp_path, "FINAGENT_LLM_MODE=replay\n")
    monkeypatch.setenv("FINAGENT_LLM_MODE", "record")
    assert load_config(path).mode == "record"


def test_invalid_mode_is_rejected(no_env, tmp_path):
    path = write_env(tmp_path, "FINAGENT_LLM_MODE=sometimes\n")
    with pytest.raises(ConfigError, match="mode"):
        load_config(path)


def test_too_small_max_tokens_is_rejected(no_env, tmp_path):
    path = write_env(tmp_path, "FINAGENT_MAX_TOKENS=150\n")
    with pytest.raises(ConfigError, match="max_tokens"):
        load_config(path)


def test_api_key_is_hidden_when_printed(no_env, tmp_path):
    path = write_env(tmp_path, f"OPENROUTER_API_KEY={FAKE_KEY}\n")
    cfg = load_config(path)
    assert FAKE_KEY not in str(cfg)
    assert FAKE_KEY not in repr(cfg)


def test_require_api_key_fails_clearly_when_missing(no_env):
    with pytest.raises(ConfigError, match="OPENROUTER_API_KEY is missing"):
        load_config(no_env).require_api_key()


def test_config_cannot_be_changed_after_loading(no_env):
    cfg = load_config(no_env)
    with pytest.raises(ValidationError):
        cfg.mode = "replay"


@pytest.mark.skipif(not DEFAULT_ENV_FILE.exists(), reason="no local .env file")
def test_real_env_file_loads_without_network():
    cfg = load_config()
    assert cfg.api_key is not None
    assert cfg.model.startswith("deepseek/")
    
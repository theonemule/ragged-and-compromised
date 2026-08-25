"""Runtime configuration loaded from local environment variables.

This module is intentionally small: it centralizes .env loading and typed
defaults so the Streamlit app, ingestion script, and smoke test use the same
Azure AI Foundry and local reranker settings.
"""

import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass
class Config:
    """Resolved application settings.

    The Azure values refer to deployment names and endpoint URLs in Azure AI
    Foundry. The reranker values control the optional local FlashRank model.
    """

    endpoint: str
    api_key: str
    chat_model: str
    embedding_model: str
    local_reranker_enabled: bool = True
    local_reranker_model: str = "ms-marco-MiniLM-L-12-v2"
    local_reranker_cache_dir: str = "./models/flashrank"
    local_reranker_max_length: int = 512
    browser_voice_control_enabled: bool = False


def _env_bool(name: str, default: bool) -> bool:
    """Parse a boolean environment variable with permissive true values."""
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    """Parse an integer environment variable, falling back on invalid input."""
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def load_config() -> Config:
    """Return current settings after applying defaults for optional values."""
    return Config(
        endpoint=os.getenv("AZURE_INFERENCE_ENDPOINT", ""),
        api_key=os.getenv("AZURE_INFERENCE_KEY", ""),
        chat_model=os.getenv("AZURE_CHAT_MODEL", "gpt-5.6-luna"),
        embedding_model=os.getenv("AZURE_EMBEDDING_MODEL", "text-embedding-ada-002"),
        local_reranker_enabled=_env_bool("LOCAL_RERANKER_ENABLED", True),
        local_reranker_model=os.getenv("LOCAL_RERANKER_MODEL", "ms-marco-MiniLM-L-12-v2"),
        local_reranker_cache_dir=os.getenv("LOCAL_RERANKER_CACHE_DIR", "./models/flashrank"),
        local_reranker_max_length=_env_int("LOCAL_RERANKER_MAX_LENGTH", 512),
        browser_voice_control_enabled=_env_bool("BROWSER_VOICE_CONTROL_ENABLED", False),
    )

"""Settings for the whole backend.

Everything that can change between machines (keys, model, limits) is read from
environment variables or from a .env file in the project root. Nothing secret
lives in the code.
"""
import os
from dataclasses import dataclass
from datetime import timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

# Pakistan has no daylight saving, so a fixed UTC+5 offset is enough and avoids
# needing the tzdata package on Windows.
PKT = timezone(timedelta(hours=5))


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")

_PROVIDERS = {
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "model": "llama-3.3-70b-versatile",
        "key_env": "GROQ_API_KEY",
        "price_in": 0.59,   # USD per 1M tokens, check the provider page for current numbers
        "price_out": 0.79,
    },
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-2.5-flash",
        "key_env": "GEMINI_API_KEY",
        "price_in": 0.30,
        "price_out": 2.50,
    },
}


# USD per 1M tokens (input, output) for the models we support on Groq.
# Check the provider page for current numbers before quoting costs in the report.
MODEL_PRICES = {
    "llama-3.3-70b-versatile": (0.59, 0.79),
    "openai/gpt-oss-120b": (0.15, 0.60),
    "gemini-2.5-flash": (0.30, 2.50),
}


@dataclass
class Settings:
    llm_provider: str
    llm_api_key: str
    llm_base_url: str
    llm_model: str
    llm_fallback_model: str         # used when the main model keeps failing (empty = no fallback)
    price_in_per_m: float
    price_out_per_m: float
    llm_timeout: int
    db_path: str
    log_dir: str
    policies_path: str
    session_spend_limit: float      # max PKR a single chat session may commit
    pending_ttl_minutes: int        # how long a confirmation request stays valid
    max_message_chars: int
    max_tool_rounds: int            # tool-calling loops per agent per turn
    max_handoffs: int
    history_window: int             # past messages sent to the model


def load_settings() -> Settings:
    provider = os.getenv("LLM_PROVIDER", "groq").lower()
    preset = _PROVIDERS.get(provider, _PROVIDERS["groq"])
    return Settings(
        llm_provider=provider,
        llm_api_key=os.getenv(preset["key_env"], os.getenv("LLM_API_KEY", "")),
        llm_base_url=os.getenv("LLM_BASE_URL", preset["base_url"]),
        llm_model=os.getenv("LLM_MODEL", preset["model"]),
        llm_fallback_model=os.getenv("LLM_FALLBACK_MODEL", "openai/gpt-oss-120b" if provider == "groq" else ""),
        price_in_per_m=float(os.getenv("LLM_PRICE_IN", preset["price_in"])),
        price_out_per_m=float(os.getenv("LLM_PRICE_OUT", preset["price_out"])),
        llm_timeout=int(os.getenv("LLM_TIMEOUT", "30")),
        db_path=os.getenv("SAHULAT_DB", "/tmp/sahulat.db" if os.getenv("VERCEL") else str(ROOT / "data" / "sahulat.db")),
        log_dir=os.getenv("SAHULAT_LOG_DIR", "/tmp/logs" if os.getenv("VERCEL") else str(ROOT / "logs")),
        policies_path=str(ROOT / "data" / "raw" / "sahulat_policies_faq.md"),
        session_spend_limit=float(os.getenv("SESSION_SPEND_LIMIT", "20000")),
        pending_ttl_minutes=int(os.getenv("PENDING_TTL_MINUTES", "10")),
        max_message_chars=int(os.getenv("MAX_MESSAGE_CHARS", "800")),
        max_tool_rounds=int(os.getenv("MAX_TOOL_ROUNDS", "5")),
        max_handoffs=int(os.getenv("MAX_HANDOFFS", "2")),
        history_window=int(os.getenv("HISTORY_WINDOW", "12")),
    )


settings = load_settings()


def price_for(model: str) -> tuple[float, float]:
    """Per-model price, falling back to the primary model's configured price."""
    return MODEL_PRICES.get(model, (settings.price_in_per_m, settings.price_out_per_m))

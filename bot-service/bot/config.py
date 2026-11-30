from functools import lru_cache
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    environment: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    log_format: Literal["json", "console"] = "console"

    core_url: str = "http://core:8000"
    internal_api_key: str = "dev-internal-key-change-me"
    redis_url: str | None = "redis://redis:6379/0"  # None -> in-memory state (single process only)

    # --- LLM (NVIDIA NIM, OpenAI-compatible) ---------------------------------------
    llm_provider: Literal["nim", "openai_compatible", "mock"] = "mock"
    llm_base_url: str = "https://integrate.api.nvidia.com/v1"
    llm_api_key: str | None = None
    llm_model: str = "meta/llama-3.3-70b-instruct"
    llm_temperature: float = 0.2
    llm_max_tokens: int = 700
    llm_timeout_seconds: float = 45.0
    llm_max_tool_rounds: int = 6
    history_max_messages: int = 30
    conversation_ttl_hours: int = 24
    pending_action_ttl_minutes: int = 15
    # Protects the (free-tier) LLM quota from abuse: messages per user per window.
    rate_limit_messages: int = 20
    rate_limit_window_seconds: int = 600

    # --- WhatsApp Cloud API --------------------------------------------------------
    whatsapp_graph_base: str = "https://graph.facebook.com/v21.0"
    whatsapp_verify_token: str | None = None  # webhook GET verification (Meta app level)
    whatsapp_app_secret: str | None = None  # platform Meta app secret (X-Hub-Signature-256)
    whatsapp_allow_unsigned: bool = False  # NEVER enable in production

    # --- Telegram --------------------------------------------------------------------
    telegram_api_base: str = "https://api.telegram.org"

    # --- Voice -------------------------------------------------------------------------
    stt_provider: Literal["none", "mock", "faster_whisper", "openai_compatible"] = "none"
    stt_model: str = "small"  # faster-whisper size, or remote model name
    stt_device: str = "cpu"
    stt_compute_type: str = "int8"
    stt_base_url: str | None = None
    stt_api_key: str | None = None
    stt_language: str = "es"
    tts_provider: Literal["none", "piper", "openai_compatible"] = "none"
    tts_piper_model: str | None = None  # path to a Spanish .onnx voice (its .onnx.json next to it)
    tts_base_url: str | None = None
    tts_api_key: str | None = None
    tts_model: str | None = None
    tts_voice: str | None = None
    tts_max_chars: int = 600
    max_inbound_audio_seconds: int = 120

    @model_validator(mode="after")
    def _production_guard(self) -> "Settings":
        if self.environment == "production":
            problems = []
            if self.internal_api_key.startswith("dev-") or len(self.internal_api_key) < 32:
                problems.append("INTERNAL_API_KEY (>= 32 random chars)")
            if self.whatsapp_allow_unsigned:
                problems.append("WHATSAPP_ALLOW_UNSIGNED must be false")
            if not self.redis_url:
                problems.append("REDIS_URL (state must be shared between replicas)")
            if self.stt_provider == "mock":
                problems.append("STT_PROVIDER=mock is for development only")
            if problems:
                raise ValueError("Insecure production configuration: " + ", ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()

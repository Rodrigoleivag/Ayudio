"""Centralised settings (environment driven)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    environment: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    log_format: Literal["json", "console"] = "console"

    database_url: str = "postgresql+asyncpg://ayudio:ayudio@postgres:5432/ayudio"
    db_pool_size: int = 10

    # --- Security -------------------------------------------------------
    # Shared secret for service-to-service calls (bot-service -> core-service).
    internal_api_key: str = "dev-internal-key-change-me"
    # Secret used to sign admin JWTs.
    jwt_secret: str = "dev-jwt-secret-change-me"  # noqa: S105 - dev default, rejected in production
    jwt_ttl_minutes: int = 8 * 60
    # Fernet key used to encrypt channel credentials at rest. Generate with:
    #   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    secrets_encryption_key: str = ""
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000", "http://localhost:5173"])
    # Tenant landings live on subdomains, e.g. r"https://([a-z0-9-]+\.)?ayudio\.cl"
    cors_origin_regex: str | None = None

    # Bootstrap platform admin (created on startup if no platform admin exists).
    bootstrap_admin_email: str | None = None
    bootstrap_admin_password: str | None = None

    # --- Email ------------------------------------------------------------
    email_backend: Literal["console", "smtp"] = "console"
    smtp_host: str = "localhost"
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_starttls: bool = True
    email_from_address: str = "reservas@ayudio.cl"

    # --- Google Calendar ---------------------------------------------------
    calendar_backend: Literal["none", "google"] = "none"
    # Platform OAuth client ("Connect Google Calendar" button in the admin panel).
    google_oauth_client_id: str | None = None
    google_oauth_client_secret: str | None = None
    google_oauth_redirect_uri: str = "http://localhost:8001/calendar/oauth/callback"
    calendar_import_days: int = 60  # how far ahead busy times are imported from Google
    # Admin panel base URL (OAuth redirects back here; also allowed by CORS).
    admin_panel_url: str = "http://localhost:3001"
    # Path to a Google service-account JSON (domain-wide delegation or calendars shared with it)
    google_service_account_file: str | None = None
    google_delegated_user: str | None = None

    # --- Knowledge / embeddings ------------------------------------------
    embedding_provider: Literal["hash", "nvidia"] = "hash"
    embedding_model: str = "baai/bge-m3"
    embedding_dim: int = 1024  # must match the vector column (migration 0001)
    nvidia_api_key: str | None = None
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"
    knowledge_max_upload_mb: int = 15
    # OCR for scanned PDFs and photos: tesseract (local, needs tesseract-ocr + tesseract-ocr-spa),
    # nim_vision (NVIDIA NIM vision model via the OpenAI-compatible chat API) or none.
    ocr_provider: Literal["none", "tesseract", "nim_vision"] = "tesseract"
    ocr_languages: str = "spa+eng"
    ocr_dpi: int = 300
    ocr_min_page_chars: int = 25  # pages with less extractable text than this are OCR'd
    ocr_max_pages: int = 40
    ocr_low_confidence: float = 60.0  # below this the admin gets a "please review" warning
    ocr_vision_model: str = "meta/llama-3.2-90b-vision-instruct"
    knowledge_chunk_chars: int = 900
    knowledge_chunk_overlap: int = 150

    # --- Channels ------------------------------------------------------------
    # Public base URL of bot-service, used to register Telegram webhooks.
    bot_public_base_url: str = "http://localhost:8000"
    # Internal URL of bot-service, used to deliver human replies of handoffs.
    bot_internal_url: str = "http://bot:8000"
    telegram_api_base: str = "https://api.telegram.org"

    # --- Worker ----------------------------------------------------------------
    worker_poll_seconds: float = 2.0
    reminder_hours_before: int = 24

    @model_validator(mode="after")
    def _production_guard(self) -> "Settings":
        """Refuse to start in production with development secrets."""
        if self.environment == "production":
            problems = []
            if self.internal_api_key.startswith("dev-") or len(self.internal_api_key) < 32:
                problems.append("INTERNAL_API_KEY (>= 32 random chars)")
            if self.jwt_secret.startswith("dev-") or len(self.jwt_secret) < 32:
                problems.append("JWT_SECRET (>= 32 random chars)")
            if not self.secrets_encryption_key:
                problems.append("SECRETS_ENCRYPTION_KEY (Fernet key)")
            if problems:
                raise ValueError("Insecure production configuration, set: " + ", ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

BACKEND_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Central environment-driven configuration for LearnShape backend."""

    model_config = SettingsConfigDict(
        env_file=BACKEND_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = "LearnShape API"
    app_env: Literal["development", "staging", "production", "test"] = "development"
    app_version: str = "1.0.0"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"

    # CORS
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Database
    database_url: str = Field(
        default="postgresql+psycopg://postgres:postgres@localhost:5432/learnshape",
        description="SQLAlchemy database connection URL.",
    )
    database_echo: bool = False
    database_pool_size: int = 10
    database_max_overflow: int = 20

    # Security / Auth
    jwt_secret_key: str = Field(
        default="dev-only-insecure-secret-change-me-in-env",
        min_length=16,
    )
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = Field(default=60, ge=5, le=10080)
    guest_session_expiry_hours: int = Field(default=24, ge=1, le=24)
    guest_document_expiry_hours: int = Field(default=24, ge=1, le=24)
    max_active_uploads_per_guest: int = Field(default=2, ge=1, le=2)
    guest_ai_requests_per_hour: int = Field(default=10, ge=1, le=100)
    guest_sessions_per_ip_per_hour: int = Field(default=5, ge=1, le=100)
    guest_cleanup_interval_minutes: int = Field(default=15, ge=1, le=1440)

    # Storage
    storage_backend: Literal["local", "azure"] = "local"
    storage_local_dir: str = "uploads"
    max_upload_size_mb: int = Field(default=20, ge=1, le=200)
    azure_storage_connection_string: str = ""
    azure_storage_container: str = "learnshape-documents"

    # Document Extraction / OCR
    tesseract_cmd: str = ""
    tesseract_lang: str = "eng"
    ocr_dpi: int = Field(default=200, ge=72, le=600)
    ocr_min_text_chars: int = Field(default=30, ge=1, le=500)

    # Chunking
    chunk_max_chars: int = Field(default=1500, ge=200, le=8000)
    chunk_overlap_chars: int = Field(default=200, ge=0, le=2000)
    chunk_min_chars: int = Field(default=120, ge=1, le=1000)

    # AI Provider
    ai_provider: Literal["none", "openai_compat", "gemini"] = "none"
    ai_api_key: str = ""
    ai_model: str = ""
    ai_base_url: str = ""
    ai_timeout_seconds: int = Field(default=60, ge=5, le=300)
    ai_max_retries: int = Field(default=3, ge=0, le=10)

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        return value.upper().strip()

    @field_validator("database_url")
    @classmethod
    def normalize_postgresql_url(cls, value: str) -> str:
        value = value.strip()
        if value.startswith("postgres://"):
            return "postgresql+psycopg://" + value.removeprefix("postgres://")
        if value.startswith("postgresql://"):
            return "postgresql+psycopg://" + value.removeprefix("postgresql://")
        return value

    @property
    def cors_origins_list(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.cors_origins.split(",")
            if origin.strip()
        ]

    @property
    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def resolved_storage_dir(self) -> Path:
        raw = Path(self.storage_local_dir)
        if raw.is_absolute():
            return raw
        return (BACKEND_ROOT / raw).resolve()

    @property
    def is_ai_configured(self) -> bool:
        return self.ai_provider != "none" and bool(self.ai_api_key.strip())

    def validate_production_safety(self) -> None:
        if self.app_env == "production":
            insecure_markers = ("change-me", "dev-only", "insecure")
            lowered = self.jwt_secret_key.lower()
            if any(marker in lowered for marker in insecure_markers) or len(self.jwt_secret_key) < 32:
                raise ValueError(
                    "JWT_SECRET_KEY must be a strong random secret (>= 32 chars) in production."
                )
            if self.debug:
                raise ValueError("DEBUG must be false in production.")
            database_url = make_url(self.database_url)
            if (
                not database_url.drivername.startswith("postgresql")
                or not database_url.host
                or database_url.host.lower() in {"localhost", "127.0.0.1", "::1"}
            ):
                raise ValueError("Production DATABASE_URL must point to a remote PostgreSQL database.")
            if self.max_upload_size_mb > 15:
                raise ValueError("MAX_UPLOAD_SIZE_MB must be 15 or less in production.")
            if not self.cors_origins_list or "*" in self.cors_origins_list:
                raise ValueError("CORS_ORIGINS must list explicit frontend origins in production.")
            if self.storage_backend != "local":
                raise ValueError("Production currently supports local ephemeral storage only.")
            api_key = self.ai_api_key.strip().lower()
            if (
                self.ai_provider != "gemini"
                or not api_key
                or api_key.startswith(("your_", "change-me", "changeme"))
                or not self.ai_model.strip()
            ):
                raise ValueError("Production requires AI_PROVIDER=gemini, AI_API_KEY, and AI_MODEL.")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.validate_production_safety()
    return settings

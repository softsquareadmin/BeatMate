from functools import lru_cache
from pathlib import Path
from uuid import UUID

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")
    database_url: str = ""
    supabase_url: str = ""
    supabase_service_role_key: str = ""
    supabase_audio_bucket: str = "recordings"
    supabase_report_bucket: str = "report-exports"
    active_organization_id: UUID = UUID("10000000-0000-0000-0000-000000000001")
    gemini_api_key: str = ""
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    default_audio_model_alias: str = "beatmate-audio"
    default_reasoning_model_alias: str = "beatmate-reasoning"
    model_config_file: str = "config/models.yaml"
    max_upload_size_mb: int = Field(50, ge=1, le=2000)
    max_retry_attempts: int = Field(2, ge=0, le=5)
    signed_url_expiry_seconds: int = Field(300, ge=30, le=3600)
    retention_days: int = Field(90, ge=1, le=3650)
    job_lease_seconds: int = Field(120, ge=30, le=3600)
    ai_timeout_seconds: int = Field(600, ge=10, le=3600)
    min_reasoning_context_tokens: int = 32768
    minutes_quota: float = Field(150.0, ge=1)


@lru_cache
def get_settings() -> Settings:
    return Settings()

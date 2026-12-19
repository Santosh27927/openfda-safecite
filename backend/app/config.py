from functools import lru_cache

from typing import Literal, Optional

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    fireworks_api_key: Optional[SecretStr] = None
    fireworks_chat_api_key: Optional[SecretStr] = None
    fireworks_rerank_api_key: Optional[SecretStr] = None
    selection_token_secret: Optional[SecretStr] = None
    selection_token_ttl_seconds: int = Field(default=300, ge=30, le=3600)
    fireworks_chat_model: str = Field(default="auto", min_length=1)
    fireworks_rerank_model: str = Field(default="fireworks/qwen3-reranker-8b", min_length=1)
    fireworks_vision_model: str = Field(default="auto", min_length=1)
    ranking_backend: Literal["auto", "local", "fireworks"] = "auto"
    openfda_api_key: Optional[SecretStr] = None
    rerank_threshold: float = Field(default=0.35, ge=0, le=1)
    backend_port: int = Field(default=8000, ge=1, le=65535)
    frontend_port: int = Field(default=5173, ge=1, le=65535)
    frontend_origin: str = "http://localhost:5173"
    max_query_length: int = Field(default=500, ge=10, le=4000)
    request_timeout_seconds: float = Field(default=8, gt=0, le=60)
    passage_selection_timeout_seconds: float = Field(default=10, gt=0, le=60)
    passage_selection_max_tokens: int = Field(default=4096, ge=256, le=16384)
    lookup_timeout_seconds: float = Field(default=20, gt=0, le=120)
    max_concurrent_lookups: int = Field(default=4, ge=1, le=64)
    openfda_cache_ttl_seconds: int = Field(default=0, ge=0, le=3600)
    openfda_cache_max_entries: int = Field(default=128, ge=1, le=10000)
    max_image_bytes: int = Field(default=4_000_000, ge=1, le=4_000_000)
    image_extraction_timeout_seconds: float = Field(default=20, gt=0, le=60)
    app_env: Literal["development", "test", "production"] = "development"
    allowed_hosts: str = "localhost,127.0.0.1,testserver"
    hsts_seconds: int = Field(default=0, ge=0, le=63072000)
    rate_limit_enabled: bool = True
    rate_limit_lookups_per_minute: int = Field(default=30, ge=1, le=10000)
    rate_limit_global_per_minute: int = Field(default=300, ge=1, le=100000)
    rate_limit_raw_per_minute: int = Field(default=60, ge=1, le=10000)
    rate_limit_image_per_minute: int = Field(default=10, ge=1, le=10000)
    sentry_dsn: Optional[SecretStr] = None
    sentry_traces_sample_rate: float = Field(default=0.0, ge=0, le=1)
    provider_max_retries: int = Field(default=2, ge=0, le=5)
    provider_retry_backoff_seconds: float = Field(default=0.2, ge=0, le=5)
    fireworks_max_retries: int = Field(default=1, ge=0, le=3)
    circuit_failure_threshold: int = Field(default=5, ge=1, le=100)
    circuit_reset_seconds: float = Field(default=30, gt=0, le=600)

    @property
    def allowed_host_list(self) -> list[str]:
        return [host.strip() for host in self.allowed_hosts.split(",") if host.strip()]

    @property
    def uses_local_ranking(self) -> bool:
        return self.ranking_backend == "local" or (
            self.ranking_backend == "auto" and self.fireworks_chat_model == "auto"
        )

    @field_validator("fireworks_api_key", "fireworks_chat_api_key", "fireworks_rerank_api_key", "openfda_api_key", "selection_token_secret", "sentry_dsn", mode="before")
    @classmethod
    def empty_secret_is_missing(cls, value):
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def validate_production_configuration(self):
        if self.app_env != "production":
            return self
        secret = self.selection_token_secret.get_secret_value() if self.selection_token_secret else ""
        if len(secret) < 32:
            raise ValueError("SELECTION_TOKEN_SECRET must be at least 32 characters in production")
        origin = self.frontend_origin.strip()
        if not origin.startswith("https://") or "localhost" in origin or "127.0.0.1" in origin:
            raise ValueError("FRONTEND_ORIGIN must be a public HTTPS origin in production")
        hosts = [host.casefold() for host in self.allowed_host_list]
        if not hosts or "*" in hosts or all(host in {"localhost", "127.0.0.1", "testserver"} for host in hosts):
            raise ValueError("ALLOWED_HOSTS must contain the public hostname in production")
        if not (self.fireworks_api_key or self.fireworks_chat_api_key):
            raise ValueError("A Fireworks chat key is required in production")
        if not self.uses_local_ranking and not (self.fireworks_rerank_api_key or self.fireworks_api_key):
            raise ValueError("A Fireworks rerank key or shared key is required for the fireworks ranking backend")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()

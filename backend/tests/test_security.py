import asyncio

import pytest
import sentry_sdk
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.middleware import RateLimitMiddleware
from app.config import Settings
from app.core.rate_limit import RateLimiter


def test_production_configuration_rejects_insecure_defaults() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="production")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="production", selection_token_secret="short",
                 frontend_origin="https://safecite.example.com", allowed_hosts="safecite.example.com",
                 fireworks_api_key="fixture")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="production", selection_token_secret="x" * 32,
                 frontend_origin="http://localhost:5173", allowed_hosts="safecite.example.com",
                 fireworks_api_key="fixture")


def test_valid_production_configuration_is_accepted() -> None:
    settings = Settings(_env_file=None, app_env="production", selection_token_secret="x" * 32,
                        frontend_origin="https://safecite.example.com", allowed_hosts="safecite.example.com",
                        fireworks_api_key="fixture")
    assert settings.app_env == "production"
    assert settings.allowed_host_list == ["safecite.example.com"]


@pytest.mark.asyncio
async def test_memory_rate_limiter_blocks_and_recovers() -> None:
    now = [0.0]
    limiter = RateLimiter(clock=lambda: now[0])
    assert limiter.active_backend == "memory"
    assert await limiter.check("lookup:ip:1.2.3.4", 2, 60) == (True, 0)
    assert await limiter.check("lookup:ip:1.2.3.4", 2, 60) == (True, 0)
    allowed, retry_after = await limiter.check("lookup:ip:1.2.3.4", 2, 60)
    assert not allowed and 1 <= retry_after <= 60
    now[0] = 61.0
    assert await limiter.check("lookup:ip:1.2.3.4", 2, 60) == (True, 0)


def test_rate_limit_middleware_returns_429_with_retry_after() -> None:
    settings = Settings(_env_file=None, rate_limit_enabled=True, rate_limit_lookups_per_minute=1,
                        rate_limit_global_per_minute=10)
    limiter = RateLimiter(clock=lambda: 0.0)
    mini_app = FastAPI()
    mini_app.add_middleware(RateLimitMiddleware, settings=settings, limiter=limiter)

    @mini_app.post("/api/safecite/lookup")
    async def lookup_endpoint() -> dict[str, str]:
        return {"status": "ok"}

    client = TestClient(mini_app)
    assert client.post("/api/safecite/lookup").status_code == 200
    blocked = client.post("/api/safecite/lookup")
    assert blocked.status_code == 429
    assert blocked.json()["code"] == "RATE_LIMITED"
    assert int(blocked.headers["retry-after"]) >= 1


def test_rate_limit_middleware_uses_separate_image_bucket() -> None:
    settings = Settings(_env_file=None, rate_limit_enabled=True, rate_limit_lookups_per_minute=1,
                        rate_limit_image_per_minute=1, rate_limit_global_per_minute=10)
    limiter = RateLimiter(clock=lambda: 0.0)
    mini_app = FastAPI()
    mini_app.add_middleware(RateLimitMiddleware, settings=settings, limiter=limiter)

    @mini_app.post("/api/safecite/lookup")
    async def lookup_endpoint() -> dict[str, str]:
        return {"status": "lookup"}

    @mini_app.post("/api/v1/safecite/image")
    async def image_endpoint() -> dict[str, str]:
        return {"status": "image"}

    client = TestClient(mini_app)
    assert client.post("/api/safecite/lookup").status_code == 200
    assert client.post("/api/v1/safecite/image").status_code == 200
    assert client.post("/api/safecite/lookup").status_code == 429
    blocked = client.post("/api/v1/safecite/image")
    assert blocked.status_code == 429
    assert blocked.json()["code"] == "RATE_LIMITED"


def test_sentry_configuration_initializes_without_unknown_options() -> None:
    from app.main import configure_sentry

    configure_sentry(Settings(_env_file=None, sentry_dsn="https://public@example.com/1"))
    client = sentry_sdk.get_client()
    assert client.options["max_request_body_size"] == "never"
    assert client.options["data_collection"]["user_info"] is False
    assert client.options["data_collection"]["http_bodies"] == []
    assert client.options["data_collection"]["stack_frame_variables"] is False
    assert client.options["data_collection"]["frame_context_lines"] == 0
    assert client.options["data_collection"]["cookies"] == {"mode": "off"}
    assert client.options["data_collection"]["http_headers"] == {"request": {"mode": "off"}}
    assert client.options["data_collection"]["url_query_params"] == {"mode": "off"}
    assert client.options["data_collection"]["gen_ai"] == {"inputs": False, "outputs": False}
    assert client.options["data_collection"]["mcp"] == {"inputs": False, "outputs": False}
    assert client.options["data_collection"]["graphql"] == {"document": False, "variables": False}
    assert client.options["data_collection"]["database_query_data"] is False
    assert client.options["data_collection"]["queues"] is False


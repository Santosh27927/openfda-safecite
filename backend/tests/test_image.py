import asyncio
import base64
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.routes import _decode_image_payload
from app.api.schemas import ImageExtractionRequest
from app.config import Settings as AppSettings
from app.core.image_extraction import ImageExtraction, NoPrintedTextError, parse_image_extraction
from app.integrations.fireworks import FireworksClient, FireworksError
from app.main import app
from pydantic import SecretStr


class Settings:
    request_timeout_seconds = 2
    fireworks_api_key = SecretStr("test-key")
    fireworks_chat_api_key = None
    fireworks_rerank_api_key = None
    fireworks_chat_model = "auto"
    fireworks_rerank_model = "fireworks/qwen3-reranker-8b"
    fireworks_vision_model = "auto"
    fireworks_max_retries = 0
    provider_retry_backoff_seconds = 0
    circuit_failure_threshold = 5
    circuit_reset_seconds = 30


def test_parse_image_extraction_accepts_json_and_limits_candidates() -> None:
    result = parse_image_extraction('{"text":"ACETAMINOPHEN 500 mg","candidates":["acetaminophen","acetaminophen"]}')
    assert result.text == "ACETAMINOPHEN 500 mg"
    assert result.candidates == ("acetaminophen",)


def test_parse_image_extraction_bounds_text_and_filters_invalid_candidates() -> None:
    content = json.dumps({
        "text": "word " * 1200,
        "candidates": ["acetaminophen", "acetaminophen", "x" * 101, "<bad>", "Tylenol PM"],
    })
    result = parse_image_extraction(content)
    assert 3990 <= len(result.text) <= 4000
    assert result.candidates == ("acetaminophen", "Tylenol PM")


@pytest.mark.parametrize("content", [
    "",
    "not-json",
    '{"text":""}',
    '{"text":"ok","candidates":"bad"}',
    '{"text":"ok","unexpected":true}',
])
def test_parse_image_extraction_rejects_invalid_payloads(content) -> None:
    with pytest.raises(ValueError):
        parse_image_extraction(content)


def test_parse_image_extraction_identifies_empty_printed_text() -> None:
    with pytest.raises(NoPrintedTextError):
        parse_image_extraction('{"text":"   ","candidates":[]}')


@pytest.mark.asyncio
async def test_fireworks_image_request_uses_vision_model_and_data_url() -> None:
    seen = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = request.url
        seen["body"] = request.read().decode()
        return httpx.Response(200, json={
            "choices": [{"message": {"content": '{"text":"ACETAMINOPHEN","candidates":["acetaminophen"]}'},
                         "finish_reason": "stop"}]
        })

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    fireworks = FireworksClient(Settings(), client)
    result = None

    async def call():
        nonlocal result
        result = await fireworks.extract_image_text("aGVsbG8=", "image/jpeg")

    await call()
    assert result == ImageExtraction("ACETAMINOPHEN", ("acetaminophen",))
    assert str(seen["url"]).endswith("/inference/v1/chat/completions")
    assert '"model":"auto"' in seen["body"]
    assert '"data:image/jpeg;base64,aGVsbG8="' in seen["body"]
    assert "Do not identify pills by shape or color" in seen["body"]


@pytest.mark.asyncio
async def test_fireworks_empty_image_text_maps_to_no_text_code() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "choices": [{"message": {"content": '{"text":"","candidates":[]}'}, "finish_reason": "stop"}]
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        fireworks = FireworksClient(Settings(), client)
        with pytest.raises(FireworksError) as error:
            await fireworks.extract_image_text("aGVsbG8=", "image/jpeg")
    assert error.value.code == "FIREWORKS_IMAGE_NO_TEXT"


@pytest.mark.asyncio
async def test_fireworks_image_extraction_failure_is_typed() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        fireworks = FireworksClient(Settings(), client)
        with pytest.raises(FireworksError) as error:
            await fireworks.extract_image_text("aGVsbG8=", "image/jpeg")
    assert error.value.code == "FIREWORKS_VISION_MODEL_UNAVAILABLE"


def _image_body(image: bytes, mime_type: str, *, consent: bool = True) -> dict:
    return {"image_base64": base64.b64encode(image).decode(), "mime_type": mime_type, "consent": consent}


def test_image_lookup_requires_explicit_consent() -> None:
    with TestClient(app) as client:
        response = client.post("/api/v1/safecite/image", json=_image_body(b"\xff\xd8\xffrest", "image/jpeg", consent=False))
    assert response.status_code == 422
    assert response.json()["code"] == "IMAGE_CONSENT_REQUIRED"


def test_image_lookup_rejects_invalid_image_magic() -> None:
    with TestClient(app) as client:
        response = client.post("/api/v1/safecite/image", json=_image_body(b"not-an-image", "image/jpeg"))
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_IMAGE"


def test_image_lookup_rejects_oversized_images() -> None:
    huge = b"\xff\xd8\xff" + b"x" * 4_000_001
    with TestClient(app) as client:
        response = client.post("/api/v1/safecite/image", json=_image_body(huge, "image/jpeg"))
    assert response.status_code == 413
    assert response.json()["code"] == "IMAGE_TOO_LARGE"


def test_image_payload_accepts_exact_limit_with_base64_padding() -> None:
    image = b"\xff\xd8\xff" + b"x" * (4_000_000 - 3)
    encoded = base64.b64encode(image).decode("ascii")
    assert encoded.endswith("==")
    decoded = _decode_image_payload(ImageExtractionRequest(
        image_base64=encoded, mime_type="image/jpeg", consent=True))
    assert len(decoded) == 4_000_000


def test_image_validation_errors_use_image_code() -> None:
    with TestClient(app) as client:
        response = client.post("/api/v1/safecite/image", json={
            "image_base64": "aGVsbG8=", "mime_type": "image/gif", "consent": True,
        })
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid image request", "code": "INVALID_IMAGE"}


def test_image_lookup_returns_clear_no_printed_text_error(monkeypatch) -> None:
    monkeypatch.setattr("app.api.routes.get_settings", lambda: AppSettings(_env_file=None, fireworks_api_key="fixture"))

    class EmptyVision:
        async def extract_image_text(self, encoded, mime_type):
            raise FireworksError("FIREWORKS_IMAGE_NO_TEXT", "No printed package text was found")

    with TestClient(app) as client:
        real = app.state.fireworks
        app.state.fireworks = EmptyVision()
        try:
            response = client.post("/api/v1/safecite/image", json=_image_body(b"\xff\xd8\xffrest", "image/jpeg"))
        finally:
            app.state.fireworks = real
    assert response.status_code == 422
    assert response.json()["code"] == "IMAGE_NO_PRINTED_TEXT"
    assert "No printed package text was found" in response.json()["detail"]
    assert "does not identify pills by appearance" in response.json()["detail"]


def test_image_lookup_returns_printed_text_and_requires_confirmation(monkeypatch) -> None:
    monkeypatch.setattr("app.api.routes.get_settings", lambda: AppSettings(_env_file=None, fireworks_api_key="fixture"))

    class FakeVision:
        async def extract_image_text(self, encoded, mime_type):
            assert mime_type == "image/jpeg"
            return ImageExtraction("ACETAMINOPHEN 500 mg", ("acetaminophen",))

    with TestClient(app) as client:
        real = app.state.fireworks
        app.state.fireworks = FakeVision()
        try:
            response = client.post("/api/v1/safecite/image", json=_image_body(b"\xff\xd8\xffrest", "image/jpeg"))
        finally:
            app.state.fireworks = real
    assert response.status_code == 200
    body = response.json()
    assert body["text"] == "ACETAMINOPHEN 500 mg"
    assert body["candidates"] == ["acetaminophen"]
    assert any("Confirm the medication" in warning for warning in body["warnings"])
    assert any("not medical advice" in warning.casefold() for warning in body["warnings"])


class _BlockedSemaphore:
    async def acquire(self) -> bool:
        await asyncio.sleep(1)
        return True

    def release(self) -> None:
        return None


def test_image_lookup_uses_lookup_capacity_limit(monkeypatch) -> None:
    settings = AppSettings(_env_file=None, fireworks_api_key="fixture", image_extraction_timeout_seconds=0.01)
    monkeypatch.setattr("app.api.routes.get_settings", lambda: settings)
    with TestClient(app) as client:
        real_semaphore = app.state.lookup_semaphore
        app.state.lookup_semaphore = _BlockedSemaphore()
        try:
            response = client.post("/api/v1/safecite/image", json=_image_body(b"\xff\xd8\xffrest", "image/jpeg"))
        finally:
            app.state.lookup_semaphore = real_semaphore
    assert response.status_code == 503
    assert response.json()["code"] == "LOOKUP_CAPACITY_TIMEOUT"


def test_image_lookup_returns_timeout_when_vision_stalls(monkeypatch) -> None:
    class SlowVision:
        async def extract_image_text(self, encoded, mime_type):
            await asyncio.sleep(1)
            return ImageExtraction("unused", ())

    settings = AppSettings(_env_file=None, fireworks_api_key="fixture", image_extraction_timeout_seconds=0.01)
    monkeypatch.setattr("app.api.routes.get_settings", lambda: settings)
    with TestClient(app) as client:
        real_vision = app.state.fireworks
        app.state.fireworks = SlowVision()
        try:
            response = client.post("/api/v1/safecite/image", json=_image_body(b"\xff\xd8\xffrest", "image/jpeg"))
        finally:
            app.state.fireworks = real_vision
    assert response.status_code == 504
    assert response.json()["code"] == "IMAGE_EXTRACTION_TIMEOUT"

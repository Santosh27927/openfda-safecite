import json

import httpx
import pytest

from app.config import Settings
from app.integrations.fireworks import FireworksClient, FireworksError


@pytest.mark.asyncio
async def test_chat_uses_shared_key_and_rerank_uses_endpoint_override() -> None:
    calls = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.path, request.headers["Authorization"], json.loads(request.content)["model"]))
        if request.url.path.endswith("/rerank"):
            return httpx.Response(403, json={"error": {"message": "Provider details"}})
        return httpx.Response(404, json={"error": {"message": "Provider details"}})

    settings = Settings(_env_file=None, fireworks_api_key="chat-fixture", fireworks_rerank_api_key="rerank-fixture",
        fireworks_chat_model="fixture-chat", fireworks_rerank_model="fixture-reranker")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as transport:
        client = FireworksClient(settings, transport)
        with pytest.raises(FireworksError) as chat_error:
            await client.extract_medication("Look up aspirin")
        with pytest.raises(FireworksError) as rerank_error:
            await client.rerank("Look up aspirin", ["FDA fixture"])

    assert calls == [
        ("/inference/v1/chat/completions", "Bearer chat-fixture", "fixture-chat"),
        ("/inference/v1/rerank", "Bearer rerank-fixture", "fixture-reranker"),
    ]
    assert chat_error.value.code == "FIREWORKS_CHAT_MODEL_UNAVAILABLE"
    assert rerank_error.value.code == "FIREWORKS_RERANK_ACCESS_DENIED"
    assert "Provider details" not in str(chat_error.value)


@pytest.mark.asyncio
async def test_passage_selection_accepts_markers_but_rejects_model_prose() -> None:
    replies = iter([{"markers": ["[2]"]}, {"markers": ["[2]"], "answer_markdown": "Unverified prose"}])

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert request.url.path == "/inference/v1/chat/completions"
        assert body["model"] == "auto"
        assert "Selected medication" in body["messages"][1]["content"]
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(next(replies))}}]})

    settings = Settings(_env_file=None, fireworks_api_key="fixture-key", fireworks_chat_model="auto")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as transport:
        client = FireworksClient(settings, transport)
        evidence = [{"marker": "[2]", "text": "FDA fixture."}]
        assert await client.select_passages("Show FDA recalls", "aspirin", evidence) == ["[2]"]
        with pytest.raises(FireworksError, match="selection was invalid"):
            await client.select_passages("Show FDA recalls", "aspirin", evidence)


@pytest.mark.asyncio
async def test_provider_read_timeout_is_distinct_from_invalid_extraction() -> None:
    def handler(request: httpx.Request):
        raise httpx.ReadTimeout("fixture read timeout", request=request)

    settings = Settings(_env_file=None, fireworks_api_key="fixture-key", fireworks_chat_model="auto")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as transport:
        with pytest.raises(FireworksError) as error:
            await FireworksClient(settings, transport).extract_medication("Show FDA recalls for aspirin")
    assert error.value.code == "FIREWORKS_CHAT_TIMEOUT"


@pytest.mark.asyncio
async def test_passage_selection_retries_when_reasoning_exhausts_token_budget() -> None:
    calls = []
    replies = [
        {"choices": [{"finish_reason": "length", "message": {"content": None, "reasoning_content": "Long reasoning"}}]},
        {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"markers": ["[1]"]})}}]},
    ]

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content)["max_tokens"])
        return httpx.Response(200, json=replies[len(calls) - 1])

    settings = Settings(_env_file=None, fireworks_api_key="fixture-key", fireworks_chat_model="auto",
                        passage_selection_max_tokens=4096)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as transport:
        client = FireworksClient(settings, transport)
        markers = await client.select_passages("Show warnings and recalls", "metformin", [{"marker": "[1]", "text": "Fixture."}])
    assert markers == ["[1]"]
    assert calls == [4096, 8192]


@pytest.mark.asyncio
async def test_passage_selection_accepts_text_parts_in_content_list() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
            "content": [{"type": "text", "text": json.dumps({"markers": ["[1]"]})}]
        }}]})

    settings = Settings(_env_file=None, fireworks_api_key="fixture-key", fireworks_chat_model="auto")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as transport:
        client = FireworksClient(settings, transport)
        assert await client.select_passages("Show recalls", "metformin", [{"marker": "[1]", "text": "Fixture."}]) == ["[1]"]


@pytest.mark.asyncio
async def test_passage_selection_retries_truncated_json_after_length_finish() -> None:
    replies = [
        {"choices": [{"finish_reason": "length", "message": {"content": '{"markers":["[1]"'}}]},
        {"choices": [{"finish_reason": "stop", "message": {"content": '{"markers":["[1]"]}'}}]},
    ]
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=replies[calls - 1])

    settings = Settings(_env_file=None, fireworks_api_key="fixture-key", fireworks_chat_model="auto",
                        passage_selection_max_tokens=4096)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as transport:
        client = FireworksClient(settings, transport)
        assert await client.select_passages("Show recalls", "metformin", [{"marker": "[1]", "text": "Fixture."}]) == ["[1]"]
    assert calls == 2


@pytest.mark.asyncio
async def test_transient_fireworks_503_is_retried_then_succeeds() -> None:
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, json={})
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
            "content": '{"medication_name":"metformin","confidence":0.9,"is_medication_query":true,"needs_clarification":false}'
        }}]})

    settings = Settings(_env_file=None, fireworks_api_key="fixture-key", fireworks_chat_model="auto",
                        fireworks_max_retries=1, provider_retry_backoff_seconds=0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as transport:
        intent = await FireworksClient(settings, transport).extract_medication("metformin recall")
    assert intent.medication_name == "metformin"
    assert calls == 2


@pytest.mark.asyncio
async def test_fireworks_circuit_opens_after_repeated_failures() -> None:
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500, json={})

    settings = Settings(_env_file=None, fireworks_api_key="fixture-key", fireworks_chat_model="auto",
                        fireworks_max_retries=0, circuit_failure_threshold=1, circuit_reset_seconds=30)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as transport:
        client = FireworksClient(settings, transport)
        with pytest.raises(FireworksError) as first:
            await client.extract_medication("metformin recall")
        with pytest.raises(FireworksError) as second:
            await client.extract_medication("metformin recall")
    assert first.value.code == "FIREWORKS_EXTRACTION_FAILED"
    assert second.value.code == "FIREWORKS_CHAT_CIRCUIT_OPEN"
    assert calls == 1

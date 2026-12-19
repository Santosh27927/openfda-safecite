import json

import httpx
import pytest
from pydantic import SecretStr

from app.integrations.openfda import OpenFDAClient, OpenFDAError


class Settings:
    request_timeout_seconds = 2
    openfda_api_key = SecretStr("test-key")
    openfda_cache_ttl_seconds = 0
    openfda_cache_max_entries = 128


@pytest.mark.asyncio
async def test_not_found_is_empty_success_and_cacheable() -> None:
    calls = 0
    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "No matches found!"}})
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    api = OpenFDAClient(Settings(), client, ttl_seconds=600)
    first = await api.search("recalls", "metformin")
    second = await api.search("recalls", "metformin")
    assert first.records == second.records == []
    assert calls == 1
    await client.aclose()


@pytest.mark.asyncio
async def test_api_key_is_query_parameter_and_results_are_sorted() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        assert params["api_key"] == "test-key"
        return httpx.Response(200, json={"meta": {"last_updated": "20261201", "results": {"total": 2}}, "results": [
            {"recall_number": "B", "recall_initiation_date": "20250101"}, {"recall_number": "A", "recall_initiation_date": "20260101"}]})
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    api = OpenFDAClient(Settings(), client)
    result = await api.search("recalls", "metformin")
    assert [row["recall_number"] for row in result.records] == ["A", "B"]
    await client.aclose()


@pytest.mark.asyncio
async def test_query_uses_encoded_or_and_product_description_only_for_recalls() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        search = request.url.params["search"]
        assert " OR " in search
        if request.url.path.endswith("enforcement.json"):
            assert 'product_description:"aspirin"' in search
        else:
            assert "product_description" not in search
        return httpx.Response(200, json={"results": []})
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    api = OpenFDAClient(Settings(), client)
    await api.search("recalls", "aspirin")
    await api.search("labels", "aspirin")
    await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "body", "code"), [
    (302, {}, "OPENFDA_RECALLS_REDIRECTED"),
    (404, {"error": {"code": "SOMETHING_ELSE"}}, "OPENFDA_RECALLS_UNEXPECTED_404"),
    (404, {"error": {"code": "NOT_FOUND", "message": "Unknown endpoint"}}, "OPENFDA_RECALLS_UNEXPECTED_404"),
    (429, {}, "OPENFDA_RECALLS_RATE_LIMITED"),
    (200, {"results": {}}, "OPENFDA_RECALLS_MALFORMED_RESPONSE"),
    (200, {"results": ["bad"]}, "OPENFDA_RECALLS_MALFORMED_RESPONSE"),
])
async def test_invalid_openfda_responses_are_distinct_failures(status, body, code) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=body)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    api = OpenFDAClient(Settings(), client)
    with pytest.raises(OpenFDAError) as error:
        await api.search("recalls", "aspirin")
    assert error.value.code == code
    await client.aclose()


@pytest.mark.asyncio
async def test_no_store_response_with_optional_metadata_is_never_reused() -> None:
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
            json={"meta": {"results": None, "last_updated": {}}, "results": [{"id": "L-1"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        api = OpenFDAClient(Settings(), client)
        first = await api.search("labels", "metformin")
        second = await api.search("labels", "metformin")
    assert calls == 2
    assert first.records == second.records == [{"id": "L-1"}]
    assert second.total_count is None and second.last_updated is None and not second.cache_hit


@pytest.mark.asyncio
async def test_malformed_json_is_not_treated_as_empty() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="{not-json")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        api = OpenFDAClient(Settings(), client)
        with pytest.raises(OpenFDAError) as error:
            await api.search("labels", "Zyloflexin-99")
    assert error.value.code == "OPENFDA_LABELS_MALFORMED_RESPONSE"


@pytest.mark.asyncio
async def test_timeout_is_a_typed_failure_not_no_matches() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("simulated timeout", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        api = OpenFDAClient(Settings(), client)
        with pytest.raises(OpenFDAError) as error:
            await api.search("recalls", "metformin")
    assert error.value.code == "OPENFDA_RECALLS_TIMEOUT"


@pytest.mark.asyncio
async def test_max_age_zero_is_not_cached() -> None:
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, headers={"Cache-Control": "max-age=0"}, json={"results": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        api = OpenFDAClient(Settings(), client, ttl_seconds=60)
        await api.search("labels", "metformin")
        await api.search("labels", "metformin")
    assert calls == 2


@pytest.mark.asyncio
async def test_expired_entries_are_evicted_and_cache_capacity_is_bounded() -> None:
    now = [0.0]

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        api = OpenFDAClient(Settings(), client, ttl_seconds=2, max_entries=2, clock=lambda: now[0])
        await api.search("labels", "one")
        now[0] = 3.0
        await api.search("labels", "two")
        assert len(api._cache) == 1
        await api.search("labels", "three")
        assert len(api._cache) == 2


@pytest.mark.asyncio
async def test_transient_503_and_429_are_retried_then_succeed() -> None:
    class RetrySettings:
        request_timeout_seconds = 2
        openfda_api_key = None
        openfda_cache_ttl_seconds = 0
        openfda_cache_max_entries = 128
        provider_max_retries = 2
        provider_retry_backoff_seconds = 0
        circuit_failure_threshold = 5
        circuit_reset_seconds = 30

    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, json={})
        if calls == 2:
            return httpx.Response(429, json={})
        return httpx.Response(200, json={"results": [{"recall_number": "R-1", "recall_initiation_date": "20260101"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        api = OpenFDAClient(RetrySettings(), client)
        result = await api.search("recalls", "metformin")
    assert calls == 3
    assert [record["recall_number"] for record in result.records] == ["R-1"]


@pytest.mark.asyncio
async def test_circuit_opens_after_repeated_provider_failures() -> None:
    class CircuitSettings:
        request_timeout_seconds = 2
        openfda_api_key = None
        openfda_cache_ttl_seconds = 0
        openfda_cache_max_entries = 128
        provider_max_retries = 0
        provider_retry_backoff_seconds = 0
        circuit_failure_threshold = 2
        circuit_reset_seconds = 30

    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        api = OpenFDAClient(CircuitSettings(), client)
        for _ in range(2):
            with pytest.raises(OpenFDAError) as error:
                await api.search("recalls", "metformin")
            assert error.value.code == "OPENFDA_RECALLS_HTTP_500"
        with pytest.raises(OpenFDAError) as error:
            await api.search("recalls", "metformin")
    assert error.value.code == "OPENFDA_RECALLS_CIRCUIT_OPEN"
    assert calls == 2


@pytest.mark.asyncio
async def test_fetch_raw_uses_exact_record_id_and_rejects_unsafe_ids() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["search"] == 'recall_number:"R-1"'
        assert request.url.params["limit"] == "1"
        return httpx.Response(200, json={"results": [{"recall_number": "R-1", "reason_for_recall": "Contamination"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        api = OpenFDAClient(Settings(), client)
        raw = await api.fetch_raw("recalls", "R-1")
        assert raw and raw["recall_number"] == "R-1"
        with pytest.raises(OpenFDAError) as error:
            await api.fetch_raw("recalls", 'R-1" OR openfda')
        assert error.value.code == "OPENFDA_RAW_INVALID"


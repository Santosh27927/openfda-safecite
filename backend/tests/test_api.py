import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from app.api.routes import get_lookup_service
from app.api.schemas import LookupResponse, SourceStatus, Sources
from app.config import Settings
from app.core.lookup import LookupService
from app.integrations.openfda import FDAResult, OpenFDAError
from app.main import app


class FakeService:
    async def lookup(self, query: str, selected_medication=None, selection_token=None, include_raw=True) -> LookupResponse:
        assert query == "metformin recall"
        return LookupResponse(state="needs_clarification", message="Choose one medication", clarification_message="Choose one medication",
                              sources=Sources(recalls=SourceStatus(status="not_requested"), labels=SourceStatus(status="not_requested")))


def test_health_and_lookup_contract() -> None:
    app.dependency_overrides[get_lookup_service] = lambda: FakeService()
    try:
        with TestClient(app) as client:
            health = client.get("/api/health", headers={"X-Request-ID": "audit-request-1"})
            assert health.json() == {"status": "ok"}
            assert health.headers["x-request-id"] == "audit-request-1"
            assert health.headers["x-content-type-options"] == "nosniff"
            assert health.headers["cache-control"] == "no-store"
            assert client.get("/api/v1/health").json() == {"status": "ok"}
            ready = client.get("/api/ready")
            assert ready.status_code == 200 and ready.json()["status"] == "ready"
            assert "/api/query" in client.get("/openapi.json").json()["paths"]
            response = client.post("/api/safecite/lookup", json={"query": "metformin recall"})
            assert response.status_code == 200
            assert response.json()["state"] == "needs_clarification"
            compatibility = client.post("/api/query", json={"query": "metformin recall"})
            assert compatibility.status_code == 200
            assert compatibility.json()["state"] == "needs_clarification"
            versioned = client.post("/api/v1/query", json={"query": "metformin recall"})
            assert versioned.status_code == 200
            invalid = client.post("/api/safecite/lookup", json={"query": "  "})
            assert invalid.status_code == 422
            assert invalid.json()["code"] == "INVALID_QUERY"
    finally:
        app.dependency_overrides.clear()


def test_direct_evidence_route_returns_available_records_without_fireworks() -> None:
    terms = []

    class FDA:
        async def search(self, source, medication):
            terms.append((source, medication))
            if source == "labels":
                raise OpenFDAError("OPENFDA_LABELS_RATE_LIMITED", "rate limited")
            return FDAResult("enforcement", [{"recall_number": "R-1"}], "now", None, 1)

    service = LookupService(FDA(), object(), Settings(_env_file=None))
    app.dependency_overrides[get_lookup_service] = lambda: service
    try:
        with TestClient(app) as client:
            response = client.post("/api/safecite/evidence", json={"medication_name": " metformin "})
            assert response.status_code == 200
            body = response.json()
            assert body["state"] == "partial"
            assert [record["source_id"] for record in body["records"]] == ["R-1"]
            assert body["sources"]["labels"]["error_code"] == "OPENFDA_LABELS_RATE_LIMITED"
            assert body["answer_markdown"] is None and body["citations"] == []
            assert client.post("/api/safecite/evidence", json={"medication_name": " "}).status_code == 422
    finally:
        app.dependency_overrides.clear()
    assert sorted(terms) == [("labels", "metformin"), ("recalls", "metformin")]


def test_lookup_route_compresses_large_json_responses() -> None:
    class LargeResponseService:
        async def lookup(self, query: str, selected_medication=None, selection_token=None, include_raw=True) -> LookupResponse:
            return LookupResponse(state="needs_clarification", message="Choose one medication", clarification_message="Choose one medication",
                warnings=["FDA record detail " * 100],
                sources=Sources(recalls=SourceStatus(status="not_requested"), labels=SourceStatus(status="not_requested")))

    app.dependency_overrides[get_lookup_service] = lambda: LargeResponseService()
    try:
        with TestClient(app) as client:
            response = client.post("/api/safecite/lookup", json={"query": "metformin recall"}, headers={"Accept-Encoding": "gzip"})
            assert response.status_code == 200
            assert response.headers.get("content-encoding") == "gzip"
            uncompressed_size = len(json.dumps(response.json(), separators=(",", ":")).encode())
            assert int(response.headers["content-length"]) < uncompressed_size
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_disconnected_request_cancels_fda_tasks_before_releasing_capacity() -> None:
    semaphore = asyncio.Semaphore(1)
    started = asyncio.Event()
    calls, stopped, messages = [], [], []

    class PendingFDA:
        async def search(self, source, medication):
            calls.append(source)
            if len(calls) == 2:
                started.set()
            try:
                await asyncio.Event().wait()
            finally:
                assert semaphore.locked()
                stopped.append(source)

    service = LookupService(PendingFDA(), object(), Settings(_env_file=None), semaphore)
    body_sent = False

    async def receive():
        nonlocal body_sent
        if not body_sent:
            body_sent = True
            return {"type": "http.request", "body": b'{"medication_name":"metformin"}', "more_body": False}
        await started.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        messages.append(message)

    app.dependency_overrides[get_lookup_service] = lambda: service
    try:
        await asyncio.wait_for(app({
            "type": "http", "method": "POST", "path": "/api/safecite/evidence", "root_path": "", "scheme": "http",
            "headers": [(b"host", b"testserver"), (b"content-type", b"application/json")], "query_string": b"",
            "client": ("127.0.0.1", 12345), "server": ("testserver", 80),
        }, receive, send), timeout=2)
    finally:
        app.dependency_overrides.clear()

    assert sorted(stopped) == sorted(calls) == ["labels", "recalls"]
    assert not semaphore.locked()
    assert messages[0]["status"] == 499


def test_include_raw_flag_is_passed_to_lookup_service() -> None:
    seen = []

    class CaptureService:
        async def lookup(self, query, selected_medication=None, selection_token=None, include_raw=True) -> LookupResponse:
            seen.append(include_raw)
            return LookupResponse(state="no_matches", message="No records.",
                sources=Sources(recalls=SourceStatus(status="no_matches"), labels=SourceStatus(status="no_matches")))

    app.dependency_overrides[get_lookup_service] = lambda: CaptureService()
    try:
        with TestClient(app) as client:
            response = client.post("/api/v1/safecite/lookup", json={"query": "metformin", "include_raw": False})
            assert response.status_code == 200
            defaulted = client.post("/api/v1/safecite/lookup", json={"query": "metformin"})
            assert defaulted.status_code == 200
    finally:
        app.dependency_overrides.clear()
    assert seen == [False, False]


def test_raw_record_endpoint_fetches_exact_record() -> None:
    class FakeRawFDA:
        async def fetch_raw(self, source, source_id):
            assert (source, source_id) == ("recalls", "R-1")
            return {"recall_number": "R-1", "reason_for_recall": "Contamination"}

        async def close(self):
            pass

    with TestClient(app) as client:
        real = app.state.openfda
        app.state.openfda = FakeRawFDA()
        try:
            response = client.get("/api/v1/safecite/raw/recall/R-1")
            assert response.status_code == 200
            assert response.json()["raw"]["recall_number"] == "R-1"
            invalid = client.get("/api/v1/safecite/raw/unknown/R-1")
            assert invalid.status_code == 422
        finally:
            app.state.openfda = real


def test_deep_ready_validates_fireworks_credentials(monkeypatch) -> None:
    monkeypatch.setattr("app.api.routes.get_settings", lambda: Settings(_env_file=None, fireworks_api_key="fixture"))

    class FakeFireworks:
        valid = True

        async def validate_credentials(self):
            return self.valid

    with TestClient(app) as client:
        real = app.state.fireworks
        fake = FakeFireworks()
        app.state.fireworks = fake
        try:
            ok = client.get("/api/v1/ready?deep=true")
            assert ok.status_code == 200
            assert ok.json()["fireworks_validated"] is True
            fake.valid = False
            failed = client.get("/api/v1/ready?deep=true")
            assert failed.status_code == 503
            assert failed.json()["code"] == "FIREWORKS_HEALTH_FAILED"
        finally:
            app.state.fireworks = real

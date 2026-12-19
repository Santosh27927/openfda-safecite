import asyncio
import re
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Union

import httpx

from app.core.resilience import CircuitBreaker, CircuitOpenError


class OpenFDAError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class FDAResult:
    endpoint: str
    records: list[dict[str, Any]]
    fetched_at: str
    last_updated: Optional[str]
    total_count: Optional[int]
    cache_hit: bool = False


class OpenFDAClient:
    BASE = "https://api.fda.gov/drug"
    LIMITS = {"recalls": ("enforcement", 5, "recall_initiation_date"), "labels": ("label", 3, "effective_time")}
    ID_FIELDS = {"recalls": "recall_number", "labels": "id"}
    _SOURCE_ID = re.compile(r"^[A-Za-z0-9._-]{1,100}$")

    def __init__(self, settings: Any, client: Optional[httpx.AsyncClient] = None,
                 ttl_seconds: Optional[int] = None, max_entries: Optional[int] = None, clock=time.monotonic):
        self.settings = settings
        self.client = client or httpx.AsyncClient(timeout=settings.request_timeout_seconds)
        self._owns_client = client is None
        self.ttl_seconds = getattr(settings, "openfda_cache_ttl_seconds", 0) if ttl_seconds is None else ttl_seconds
        self.max_entries = getattr(settings, "openfda_cache_max_entries", 128) if max_entries is None else max_entries
        self.max_retries = getattr(settings, "provider_max_retries", 0)
        self.retry_backoff = getattr(settings, "provider_retry_backoff_seconds", 0.2)
        self._clock = clock
        self._cache: dict[tuple[str, str], tuple[float, FDAResult]] = {}
        self._lock = asyncio.Lock()
        threshold = getattr(settings, "circuit_failure_threshold", 5)
        reset_seconds = getattr(settings, "circuit_reset_seconds", 30)
        self._breakers = {source: CircuitBreaker(f"openfda_{source}", threshold, reset_seconds)
                          for source in self.LIMITS}

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    def _params(self, search: str, **extra: Union[str, int]) -> Dict[str, Union[str, int]]:
        params: Dict[str, Union[str, int]] = {"search": search, **extra}
        api_key = self.settings.openfda_api_key
        if api_key:
            params["api_key"] = api_key.get_secret_value()
        return params

    async def _get_response(self, source: str, url: str, params: Dict[str, Union[str, int]]) -> httpx.Response:
        breaker = self._breakers[source]
        try:
            breaker.before_call()
        except CircuitOpenError as exc:
            raise OpenFDAError(f"OPENFDA_{source.upper()}_CIRCUIT_OPEN", "OpenFDA is temporarily unavailable") from exc
        for attempt in range(self.max_retries + 1):
            try:
                response = await self.client.get(url, params=params)
                if response.status_code in {429, 500, 502, 503, 504} and attempt < self.max_retries:
                    await asyncio.sleep(self.retry_backoff * (2 ** attempt))
                    continue
                return response
            except httpx.TimeoutException as exc:
                if attempt < self.max_retries:
                    await asyncio.sleep(self.retry_backoff * (2 ** attempt))
                    continue
                raise OpenFDAError(f"OPENFDA_{source.upper()}_TIMEOUT", "OpenFDA request timed out") from exc
            except httpx.HTTPError as exc:
                if isinstance(exc, httpx.TransportError) and attempt < self.max_retries:
                    await asyncio.sleep(self.retry_backoff * (2 ** attempt))
                    continue
                raise OpenFDAError(f"OPENFDA_{source.upper()}_CONNECTION_FAILED", "OpenFDA request failed") from exc
        raise OpenFDAError(f"OPENFDA_{source.upper()}_CONNECTION_FAILED", "OpenFDA request failed")

    async def search(self, source: str, medication: str) -> FDAResult:
        endpoint, limit, date_field = self.LIMITS[source]
        key = (source, medication.casefold())
        now = self._clock()
        async with self._lock:
            expired = [cache_key for cache_key, (expires_at, _) in self._cache.items() if expires_at <= now]
            for cache_key in expired:
                self._cache.pop(cache_key, None)
            cached = self._cache.get(key)
            if cached and cached[0] > now:
                return replace(cached[1], cache_hit=True)
        search_fields = [f'openfda.generic_name:"{medication}"', f'openfda.brand_name:"{medication}"']
        if source == "recalls":
            search_fields.append(f'product_description:"{medication}"')
        search = " OR ".join(search_fields)
        params = self._params(search, sort=f"{date_field}:desc", limit=limit)
        url = f"{self.BASE}/{endpoint}.json"
        breaker = self._breakers[source]
        try:
            response = await self._get_response(source, url, params)
            result = await self._parse_search_response(source, endpoint, limit, date_field, key, response)
            breaker.record_success()
            return result
        except OpenFDAError as exc:
            if not exc.code.endswith("CIRCUIT_OPEN"):
                breaker.record_failure()
            raise

    async def _parse_search_response(self, source: str, endpoint: str, limit: int, date_field: str,
                                     key: tuple[str, str], response: httpx.Response) -> FDAResult:
        fetched_at = datetime.now(timezone.utc).isoformat()
        if 300 <= response.status_code < 400:
            raise OpenFDAError(f"OPENFDA_{source.upper()}_REDIRECTED", "OpenFDA returned an unexpected redirect")
        if response.status_code == 429:
            raise OpenFDAError(f"OPENFDA_{source.upper()}_RATE_LIMITED", "OpenFDA rate limit was reached")
        if response.status_code == 404:
            try:
                body = response.json()
            except ValueError as exc:
                raise OpenFDAError(f"OPENFDA_{source.upper()}_MALFORMED_RESPONSE", "OpenFDA returned malformed JSON") from exc
            error = body.get("error") if isinstance(body, dict) else None
            if (isinstance(error, dict) and error.get("code") == "NOT_FOUND"
                    and error.get("message") == "No matches found!"):
                result = FDAResult(endpoint, [], fetched_at, None, 0)
                await self._store(key, result, response)
                return result
            raise OpenFDAError(f"OPENFDA_{source.upper()}_UNEXPECTED_404", "OpenFDA returned an unrelated 404")
        if response.is_error:
            raise OpenFDAError(f"OPENFDA_{source.upper()}_HTTP_{response.status_code}", f"OpenFDA returned HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise OpenFDAError(f"OPENFDA_{source.upper()}_MALFORMED_RESPONSE", "OpenFDA returned malformed JSON") from exc
        records = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(records, list) or any(not isinstance(item, dict) for item in records):
            raise OpenFDAError(f"OPENFDA_{source.upper()}_MALFORMED_RESPONSE", "OpenFDA response had invalid results")
        meta = payload.get("meta")
        meta = meta if isinstance(meta, dict) else {}
        result_metadata = meta.get("results")
        total = result_metadata.get("total") if isinstance(result_metadata, dict) else None
        if isinstance(total, str) and len(total) <= 20 and total.isdecimal():
            total = int(total)
        if type(total) is not int or total < 0:
            total = None
        if total is not None or len(records) > limit:
            total = max(total or 0, len(records))
        last_updated = meta.get("last_updated")
        records.sort(key=lambda item: (str(item.get(date_field, "")), str(item.get("recall_number", item.get("id", "")))), reverse=True)
        result = FDAResult(endpoint, records[:limit], fetched_at, last_updated if isinstance(last_updated, str) else None, total)
        await self._store(key, result, response)
        return result

    async def fetch_raw(self, source: str, source_id: str) -> Optional[dict[str, Any]]:
        if source not in self.LIMITS or not self._SOURCE_ID.match(source_id):
            raise OpenFDAError("OPENFDA_RAW_INVALID", "Invalid FDA record identifier")
        endpoint = self.LIMITS[source][0]
        id_field = self.ID_FIELDS[source]
        params = self._params(f'{id_field}:"{source_id}"', limit=1)
        url = f"{self.BASE}/{endpoint}.json"
        breaker = self._breakers[source]
        try:
            response = await self._get_response(source, url, params)
            if 300 <= response.status_code < 400:
                raise OpenFDAError(f"OPENFDA_{source.upper()}_REDIRECTED", "OpenFDA returned an unexpected redirect")
            if response.status_code == 404:
                try:
                    body = response.json()
                except ValueError as exc:
                    raise OpenFDAError(f"OPENFDA_{source.upper()}_MALFORMED_RESPONSE", "OpenFDA returned malformed JSON") from exc
                error = body.get("error") if isinstance(body, dict) else None
                if isinstance(error, dict) and error.get("code") == "NOT_FOUND":
                    breaker.record_success()
                    return None
                raise OpenFDAError(f"OPENFDA_{source.upper()}_UNEXPECTED_404", "OpenFDA returned an unrelated 404")
            if response.status_code == 429:
                raise OpenFDAError(f"OPENFDA_{source.upper()}_RATE_LIMITED", "OpenFDA rate limit was reached")
            if response.is_error:
                raise OpenFDAError(f"OPENFDA_{source.upper()}_HTTP_{response.status_code}", f"OpenFDA returned HTTP {response.status_code}")
            try:
                payload = response.json()
            except ValueError as exc:
                raise OpenFDAError(f"OPENFDA_{source.upper()}_MALFORMED_RESPONSE", "OpenFDA returned malformed JSON") from exc
            records = payload.get("results") if isinstance(payload, dict) else None
            if not isinstance(records, list) or any(not isinstance(item, dict) for item in records):
                raise OpenFDAError(f"OPENFDA_{source.upper()}_MALFORMED_RESPONSE", "OpenFDA response had invalid results")
            breaker.record_success()
            return records[0] if records else None
        except OpenFDAError as exc:
            if not exc.code.endswith("CIRCUIT_OPEN"):
                breaker.record_failure()
            raise

    async def _store(self, key: tuple[str, str], result: FDAResult, response: httpx.Response) -> None:
        if self.ttl_seconds <= 0 or self.max_entries <= 0:
            return
        directives: dict[str, Optional[str]] = {}
        for directive in response.headers.get("Cache-Control", "").split(","):
            name, separator, value = directive.partition("=")
            directives[name.strip().casefold()] = value.strip().strip('"') if separator else None
        if "no-store" in directives or "no-cache" in directives:
            return
        max_age = directives.get("max-age")
        ttl = self.ttl_seconds
        if max_age is not None:
            try:
                ttl = min(ttl, max(0, int(max_age) - int(response.headers.get("Age", "0"))))
            except ValueError:
                ttl = 0
        if ttl <= 0:
            return
        now = self._clock()
        async with self._lock:
            expired = [cache_key for cache_key, (expires_at, _) in self._cache.items() if expires_at <= now]
            for cache_key in expired:
                self._cache.pop(cache_key, None)
            if key not in self._cache and len(self._cache) >= self.max_entries:
                oldest = min(self._cache, key=lambda cache_key: self._cache[cache_key][0])
                self._cache.pop(oldest, None)
            self._cache[key] = (now + ttl, result)

import hashlib
import json
import logging
import time
import uuid
from typing import Any, Callable, Optional

from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import Settings
from app.core.rate_limit import RateLimiter

access_logger = logging.getLogger("safecite.access")
_VALID_REQUEST_ID = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")


def _request_id_from_scope(scope: Scope) -> str:
    for key, value in scope.get("headers", []):
        if key == b"x-request-id":
            candidate = value.decode("latin-1", errors="ignore")
            if 1 <= len(candidate) <= 64 and all(char in _VALID_REQUEST_ID for char in candidate):
                return candidate
    return uuid.uuid4().hex


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = _request_id_from_scope(scope)
        scope.setdefault("state", {})["request_id"] = request_id
        started = time.perf_counter()
        status_code = 500

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            access_logger.info(json.dumps({
                "event": "http_request",
                "request_id": request_id,
                "method": scope.get("method", ""),
                "path": scope.get("path", ""),
                "status": status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            }, separators=(",", ":")))


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp, settings: Settings):
        self.app = app
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("X-Frame-Options", "DENY")
                headers.setdefault("Referrer-Policy", "no-referrer")
                headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
                headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
                if scope.get("path", "").startswith("/api/"):
                    headers.setdefault("Cache-Control", "no-store")
                if self.settings.hsts_seconds > 0:
                    headers.setdefault("Strict-Transport-Security", f"max-age={self.settings.hsts_seconds}; includeSubDomains")
            await send(message)

        await self.app(scope, receive, send_with_headers)


class RateLimitMiddleware:
    IMAGE_PATHS = {
        "/api/safecite/image", "/api/v1/safecite/image",
    }
    LOOKUP_PATHS = {
        "/api/safecite/lookup", "/api/query", "/api/v1/safecite/lookup", "/api/v1/query",
        "/api/safecite/evidence", "/api/v1/safecite/evidence",
    }

    def __init__(self, app: ASGIApp, settings: Settings, limiter: RateLimiter):
        self.app = app
        self.settings = settings
        self.limiter = limiter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self.settings.rate_limit_enabled:
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        method = scope.get("method", "")
        if method == "POST" and path in self.LOOKUP_PATHS:
            per_ip_limit = self.settings.rate_limit_lookups_per_minute
            bucket = "lookup"
        elif method == "GET" and (path.startswith("/api/safecite/raw/") or path.startswith("/api/v1/safecite/raw/")):
            per_ip_limit = self.settings.rate_limit_raw_per_minute
            bucket = "raw"
        elif method == "POST" and path in self.IMAGE_PATHS:
            per_ip_limit = self.settings.rate_limit_image_per_minute
            bucket = "image"
        else:
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        client_ip = client[0] if client and client[0] else "unknown"
        client_key = hashlib.sha256(client_ip.encode("utf-8")).hexdigest()[:16]
        allowed, retry_after = await self.limiter.check(f"{bucket}:ip:{client_key}", per_ip_limit, 60)
        if allowed:
            allowed, retry_after = await self.limiter.check(f"{bucket}:global", self.settings.rate_limit_global_per_minute, 60)
        if allowed:
            await self.app(scope, receive, send)
            return
        response = JSONResponse(
            status_code=429,
            content={"detail": "Too many lookup requests. Please retry shortly.", "code": "RATE_LIMITED"},
            headers={"Retry-After": str(retry_after)},
        )
        await response(scope, receive, send)

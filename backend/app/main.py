import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.errors import http_error_handler, validation_error_handler
from app.api.middleware import RateLimitMiddleware, RequestContextMiddleware, SecurityHeadersMiddleware
from app.api.routes import router
from app.config import get_settings
from app.core.rate_limit import RateLimiter
from app.integrations.fireworks import FireworksClient
from app.integrations.openfda import OpenFDAClient

try:
    import sentry_sdk
except ImportError:  # pragma: no cover - optional dependency
    sentry_sdk = None

settings = get_settings()


def configure_sentry(app_settings) -> None:
    if app_settings.sentry_dsn and sentry_sdk is not None:
        sentry_sdk.init(
            dsn=app_settings.sentry_dsn.get_secret_value(),
            environment=app_settings.app_env,
            max_request_body_size="never",
            data_collection={
                "user_info": False,
                "http_bodies": [],
                "stack_frame_variables": False,
                "frame_context_lines": 0,
                "cookies": {"mode": "off"},
                "http_headers": {"request": {"mode": "off"}},
                "url_query_params": {"mode": "off"},
                "gen_ai": {"inputs": False, "outputs": False},
                "mcp": {"inputs": False, "outputs": False},
                "graphql": {"document": False, "variables": False},
                "database_query_data": False,
                "queues": False,
            },
            traces_sample_rate=app_settings.sentry_traces_sample_rate,
        )


configure_sentry(settings)


def _configure_logging() -> None:
    logger = logging.getLogger("safecite")
    if logger.handlers:
        return
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


_configure_logging()
rate_limiter = RateLimiter()


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.openfda = OpenFDAClient(settings)
    app.state.fireworks = FireworksClient(settings)
    app.state.lookup_semaphore = asyncio.Semaphore(settings.max_concurrent_lookups)
    app.state.rate_limiter = rate_limiter
    yield
    await app.state.openfda.close()
    await app.state.fireworks.close()
    await app.state.rate_limiter.close()


app = FastAPI(title="SafeCite API", version="0.2.0", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_host_list)
app.add_middleware(RateLimitMiddleware, settings=settings, limiter=rate_limiter)
app.add_middleware(SecurityHeadersMiddleware, settings=settings)
app.add_middleware(CORSMiddleware, allow_origins=[settings.frontend_origin], allow_credentials=False,
                   allow_methods=["GET", "POST"], allow_headers=["Content-Type"])
app.add_middleware(RequestContextMiddleware)
app.add_exception_handler(RequestValidationError, validation_error_handler)
app.add_exception_handler(StarletteHTTPException, http_error_handler)
app.include_router(router)

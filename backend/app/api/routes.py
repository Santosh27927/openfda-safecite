import asyncio
import base64
import binascii
from typing import Any, Coroutine, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.api.schemas import (
    EvidenceRequest, HealthResponse, ImageExtractionRequest, ImageExtractionResponse,
    LookupRequest, LookupResponse, RawRecordResponse, ReadyResponse,
)
from app.config import get_settings
from app.core.lookup import LookupService
from app.integrations.fireworks import FireworksError
from app.integrations.openfda import OpenFDAError

router = APIRouter()


def get_lookup_service(request: Request) -> LookupService:
    settings = get_settings()
    return LookupService(request.app.state.openfda, request.app.state.fireworks, settings, request.app.state.lookup_semaphore)


async def _wait_for_disconnect(request: Request) -> None:
    while (await request.receive())["type"] != "http.disconnect":
        pass


async def _run_until_disconnect(request: Request, operation: Coroutine[Any, Any, Any]) -> Any:
    lookup_task = asyncio.create_task(operation)
    disconnect_task = asyncio.create_task(_wait_for_disconnect(request))
    try:
        done, _ = await asyncio.wait((lookup_task, disconnect_task), return_when=asyncio.FIRST_COMPLETED)
        if lookup_task in done:
            return lookup_task.result()
        disconnect_task.result()
        return Response(status_code=499)
    finally:
        for task in (lookup_task, disconnect_task):
            if not task.done():
                task.cancel()
        await asyncio.gather(lookup_task, disconnect_task, return_exceptions=True)


@router.get("/api/health", response_model=HealthResponse)
@router.get("/api/v1/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get("/api/ready", response_model=ReadyResponse)
@router.get("/api/v1/ready", response_model=ReadyResponse)
async def ready(request: Request, deep: bool = False) -> ReadyResponse:
    settings = get_settings()
    limiter = getattr(request.app.state, "rate_limiter", None)
    fireworks_configured = bool(settings.fireworks_chat_api_key or settings.fireworks_api_key)
    validated: Optional[bool] = None
    if deep:
        if not fireworks_configured:
            raise HTTPException(status_code=503, detail="Fireworks is not configured.",
                                headers={"X-Error-Code": "FIREWORKS_HEALTH_FAILED"})
        try:
            validated = await asyncio.wait_for(request.app.state.fireworks.validate_credentials(), timeout=3.0)
        except asyncio.TimeoutError:
            validated = False
        if not validated:
            raise HTTPException(status_code=503, detail="Fireworks credentials could not be validated.",
                                headers={"X-Error-Code": "FIREWORKS_HEALTH_FAILED"})
    return ReadyResponse(
        status="ready",
        environment=settings.app_env,
        fireworks_configured=fireworks_configured,
        fireworks_validated=validated,
        openfda_api_key_configured=bool(settings.openfda_api_key),
        rate_limit_backend=limiter.active_backend if limiter is not None else "memory",
    )


@router.post("/api/query", response_model=LookupResponse)
@router.post("/api/v1/query", response_model=LookupResponse)
@router.post("/api/safecite/lookup", response_model=LookupResponse)
@router.post("/api/v1/safecite/lookup", response_model=LookupResponse)
async def lookup(payload: LookupRequest, request: Request, service: LookupService = Depends(get_lookup_service)) -> Union[LookupResponse, Response]:
    settings = get_settings()
    if len(payload.query) > settings.max_query_length:
        raise HTTPException(status_code=422, detail="Query exceeds the maximum allowed length", headers={"X-Error-Code": "INVALID_QUERY"})
    return await _run_until_disconnect(
        request, service.lookup(payload.query, payload.selected_medication, payload.selection_token, payload.include_raw))


@router.post("/api/safecite/evidence", response_model=LookupResponse)
@router.post("/api/v1/safecite/evidence", response_model=LookupResponse)
async def evidence(payload: EvidenceRequest, request: Request, service: LookupService = Depends(get_lookup_service)) -> Union[LookupResponse, Response]:
    return await _run_until_disconnect(request, service.lookup_evidence(payload.medication_name, payload.include_raw))


async def _fetch_raw_with_capacity(request: Request, source: str, source_id: str):
    settings = get_settings()
    semaphore = request.app.state.lookup_semaphore
    loop = asyncio.get_running_loop()
    deadline = loop.time() + settings.lookup_timeout_seconds
    acquired = False
    try:
        await asyncio.wait_for(semaphore.acquire(), timeout=max(0.0, deadline - loop.time()))
        acquired = True
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise asyncio.TimeoutError()
        return await asyncio.wait_for(request.app.state.openfda.fetch_raw(source, source_id), timeout=remaining)
    except asyncio.TimeoutError as exc:
        raise HTTPException(
            status_code=503,
            detail="SafeCite is handling its maximum number of live lookups. Please retry shortly.",
            headers={"X-Error-Code": "LOOKUP_CAPACITY_TIMEOUT", "Retry-After": "5"},
        ) from exc
    finally:
        if acquired:
            semaphore.release()


def _decode_image_payload(payload: ImageExtractionRequest) -> bytes:
    if not payload.consent:
        raise HTTPException(status_code=422, detail="Image lookup requires explicit consent.",
                            headers={"X-Error-Code": "IMAGE_CONSENT_REQUIRED"})
    encoded = payload.image_base64
    if encoded.startswith("data:"):
        try:
            _, encoded = encoded.split(",", 1)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid image payload.",
                                headers={"X-Error-Code": "INVALID_IMAGE"}) from exc
    maximum_base64_length = 4 * ((int(get_settings().max_image_bytes) + 2) // 3)
    if len(encoded) > maximum_base64_length:
        raise HTTPException(status_code=413, detail="Image is too large.",
                            headers={"X-Error-Code": "IMAGE_TOO_LARGE"})
    try:
        image = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise HTTPException(status_code=422, detail="Invalid image payload.",
                            headers={"X-Error-Code": "INVALID_IMAGE"}) from exc
    if len(image) > get_settings().max_image_bytes:
        raise HTTPException(status_code=413, detail="Image is too large.",
                            headers={"X-Error-Code": "IMAGE_TOO_LARGE"})
    magic_ok = (
        payload.mime_type == "image/jpeg" and image.startswith(b"\xff\xd8\xff")
    ) or (
        payload.mime_type == "image/png" and image.startswith(b"\x89PNG\r\n\x1a\n")
    )
    if not magic_ok or not image:
        raise HTTPException(status_code=422, detail="Unsupported or invalid image.",
                            headers={"X-Error-Code": "INVALID_IMAGE"})
    return image


async def _extract_image_with_capacity(request: Request, encoded: str, mime_type: str):
    settings = get_settings()
    semaphore = request.app.state.lookup_semaphore
    loop = asyncio.get_running_loop()
    deadline = loop.time() + settings.image_extraction_timeout_seconds
    acquired = False
    try:
        await asyncio.wait_for(semaphore.acquire(), timeout=max(0.0, deadline - loop.time()))
        acquired = True
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise asyncio.TimeoutError()
        return await asyncio.wait_for(
            request.app.state.fireworks.extract_image_text(encoded, mime_type), timeout=remaining)
    except asyncio.TimeoutError as exc:
        if not acquired:
            raise HTTPException(
                status_code=503,
                detail="SafeCite is handling its maximum number of live lookups. Please retry shortly.",
                headers={"X-Error-Code": "LOOKUP_CAPACITY_TIMEOUT", "Retry-After": "5"},
            ) from exc
        raise HTTPException(status_code=504, detail="Image extraction timed out. Please retry with a clearer photo.",
                            headers={"X-Error-Code": "IMAGE_EXTRACTION_TIMEOUT", "Retry-After": "10"}) from exc
    finally:
        if acquired:
            semaphore.release()


@router.post("/api/safecite/image", response_model=ImageExtractionResponse)
@router.post("/api/v1/safecite/image", response_model=ImageExtractionResponse)
async def image_lookup(payload: ImageExtractionRequest, request: Request) -> Union[ImageExtractionResponse, Response]:
    image = _decode_image_payload(payload)
    encoded = base64.b64encode(image).decode("ascii")
    settings = get_settings()
    if not (settings.fireworks_api_key or settings.fireworks_chat_api_key):
        raise HTTPException(status_code=503, detail="Fireworks image extraction is not configured.",
                            headers={"X-Error-Code": "FIREWORKS_NOT_CONFIGURED"})
    try:
        extraction = await _run_until_disconnect(
            request, _extract_image_with_capacity(request, encoded, payload.mime_type))
    except FireworksError as exc:
        if exc.code == "FIREWORKS_IMAGE_NO_TEXT":
            raise HTTPException(
                status_code=422,
                detail="No printed package text was found. Upload a photo of the medication label; SafeCite does not identify pills by appearance.",
                headers={"X-Error-Code": "IMAGE_NO_PRINTED_TEXT"},
            ) from exc
        raise HTTPException(status_code=502, detail="Image extraction could not be completed. Please retry with a clearer photo.",
                            headers={"X-Error-Code": exc.code}) from exc
    if isinstance(extraction, Response):
        return extraction
    return ImageExtractionResponse(
        text=extraction.text,
        candidates=list(extraction.candidates),
        warnings=[
            "Photo lookup reads printed package text only. Confirm the medication before searching FDA records.",
            "Photo lookup is not medical advice and must not be used for pill identification.",
        ],
    )


@router.get("/api/safecite/raw/{source_type}/{source_id}", response_model=RawRecordResponse)
@router.get("/api/v1/safecite/raw/{source_type}/{source_id}", response_model=RawRecordResponse)
async def raw_record(source_type: str, source_id: str, request: Request) -> Union[RawRecordResponse, Response]:
    if source_type not in {"recall", "label"}:
        raise HTTPException(status_code=422, detail="Invalid FDA record type", headers={"X-Error-Code": "INVALID_RECORD_ID"})
    source = "recalls" if source_type == "recall" else "labels"
    try:
        raw = await _run_until_disconnect(request, _fetch_raw_with_capacity(request, source, source_id))
    except OpenFDAError as exc:
        if exc.code == "OPENFDA_RAW_INVALID":
            raise HTTPException(status_code=422, detail="Invalid FDA record identifier", headers={"X-Error-Code": "INVALID_RECORD_ID"}) from exc
        raise HTTPException(status_code=502, detail="The FDA source is temporarily unavailable. Please retry shortly.",
                            headers={"X-Error-Code": exc.code}) from exc
    if isinstance(raw, Response):
        return raw
    if raw is None:
        raise HTTPException(status_code=404, detail="FDA record was not found.", headers={"X-Error-Code": "FDA_RECORD_NOT_FOUND"})
    return RawRecordResponse(source_type=source_type, source_id=source_id, raw=raw)

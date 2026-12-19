from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException


async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    if request.url.path.endswith("/safecite/image"):
        return JSONResponse(status_code=422, content={"detail": "Invalid image request", "code": "INVALID_IMAGE"})
    return JSONResponse(status_code=422, content={"detail": "Invalid lookup request", "code": "INVALID_QUERY"})


async def http_error_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    content = {"detail": exc.detail}
    code = (exc.headers or {}).get("X-Error-Code")
    if code:
        content["code"] = code
    return JSONResponse(status_code=exc.status_code, content=content, headers=exc.headers)

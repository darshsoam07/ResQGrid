"""Unified API error contract.

Every API error response has the shape::

    {"error": {"code": str, "message": str, "details": Any, "request_id": str}}

``/health``, ``/ready`` and ``/metrics`` keep their original shapes.
"""
from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException


class ApiError(Exception):
    """Raise anywhere in a router to emit the unified error envelope."""

    def __init__(self, status_code: int, code: str, message: str, details=None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


def _request_id(request: Request) -> str:
    return getattr(request.state, "request_id", None) or request.headers.get("x-request-id") or "unknown"


def envelope(request: Request, status_code: int, code: str, message: str, details=None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "details": details, "request_id": _request_id(request)}},
    )


_CODE_BY_STATUS = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    409: "conflict",
    422: "validation_error",
    429: "rate_limited",
    503: "service_unavailable",
}


async def api_error_handler(request: Request, exc: ApiError):
    return envelope(request, exc.status_code, exc.code, exc.message, exc.details)


async def http_error_handler(request: Request, exc: StarletteHTTPException):
    detail = exc.detail
    if isinstance(detail, dict) and "code" in detail:
        return envelope(request, exc.status_code, detail["code"], detail.get("message", "Error"), detail.get("details"))
    message = detail if isinstance(detail, str) else "Request failed"
    return envelope(request, exc.status_code, _CODE_BY_STATUS.get(exc.status_code, "http_error"), message)


async def validation_error_handler(request: Request, exc: RequestValidationError):
    details = [{"loc": [str(p) for p in e.get("loc", [])], "msg": e.get("msg", ""), "type": e.get("type", "")} for e in exc.errors()]
    return envelope(request, 422, "validation_error", "Request validation failed", details)


def register_error_handlers(app):
    app.add_exception_handler(ApiError, api_error_handler)
    app.add_exception_handler(StarletteHTTPException, http_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)

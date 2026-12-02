"""Correlation IDs, structured JSON access logs and latency capture.

- ``X-Request-ID``: preserved when the incoming header is a valid UUID,
  otherwise a fresh UUIDv4 is generated. It is set on the response and on
  ``request.state.request_id`` so error envelopes and audit rows can use it.
- ``actor_id``: best-effort decode of the JWT subject (unverified here;
  real verification happens in the auth dependencies) for log correlation.
- One structured JSON log line per request: request_id, method, path,
  status_code, latency_ms, actor_id.
"""
import json
import logging
import time
import uuid

import jwt as pyjwt
from starlette.middleware.base import BaseHTTPMiddleware

logger = logging.getLogger("resqgrid.request")


def _valid_uuid(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        return None


def actor_id_from_request(request) -> str | None:
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        try:
            claims = pyjwt.decode(auth[7:], options={"verify_signature": False})
            sub = claims.get("sub")
            return str(sub) if sub else None
        except Exception:
            return None
    return None


class RequestContextMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, latency_buffer=None):
        super().__init__(app)
        self.latency_buffer = latency_buffer

    async def dispatch(self, request, call_next):
        request_id = _valid_uuid(request.headers.get("x-request-id")) or str(uuid.uuid4())
        request.state.request_id = request_id
        actor_id = actor_id_from_request(request)
        request.state.actor_id = actor_id
        start = time.perf_counter()
        response = await call_next(request)
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        if self.latency_buffer is not None:
            self.latency_buffer.append(latency_ms / 1000.0)
        response.headers["X-Request-ID"] = request_id
        logger.info(json.dumps({
            "request_id": request_id,
            "method": request.method,
            "path": request.url.path,
            "status_code": response.status_code,
            "latency_ms": latency_ms,
            "actor_id": actor_id,
        }))
        return response

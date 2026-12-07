import hashlib
import os
from fastapi import Request

from .config import get_settings
from .errors import ApiError
from .middleware import actor_id_from_request
from .redis_client import redis_wrapper


def _rate_limit_enabled() -> bool:
    if os.getenv("RATE_LIMIT_ENABLED", "").lower() == "false":
        return False
    return bool(get_settings().rate_limit_enabled)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


async def _enforce_bucket(key: str, limit: int, window_s: int) -> None:
    count = await redis_wrapper.incr_rate(key, window_s)
    if count > limit:
        raise ApiError(
            429,
            "rate_limited",
            "Rate limit exceeded",
            {"retry_after_s": window_s},
        )


async def check_rate_limit(request: Request):
    if not _rate_limit_enabled():
        return
    # Only limit SOS POST
    if request.method != "POST" or "/sos" not in request.url.path:
        return
    settings = get_settings()
    # Key by authenticated user when a Bearer token is present, else by IP.
    actor_id = actor_id_from_request(request)
    key = f"rl:user:{actor_id}" if actor_id else f"rl:{_client_ip(request)}"
    await _enforce_bucket(key, settings.rate_limit_requests, settings.rate_limit_window_s)


async def check_auth_rate_limit(
    request: Request,
    *,
    scope: str,
    account_identifier: str | None = None,
    session_id: str | None = None,
) -> None:
    """Rate limit authentication endpoints by IP and optional verified session/account."""
    if not _rate_limit_enabled():
        return
    settings = get_settings()
    limit = settings.auth_rate_limit_requests
    window_s = settings.auth_rate_limit_window_s

    if session_id:
        await _enforce_bucket(f"rl:auth:{scope}:sid:{session_id}", limit, window_s)
        return

    await _enforce_bucket(f"rl:auth:{scope}:ip:{_client_ip(request)}", limit, window_s)
    if account_identifier:
        acct_hash = hashlib.sha256(account_identifier.strip().lower().encode("utf-8")).hexdigest()[:16]
        await _enforce_bucket(f"rl:auth:{scope}:acct:{acct_hash}", limit, window_s)

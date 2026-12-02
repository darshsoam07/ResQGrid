from fastapi import Request, HTTPException
from .config import get_settings
from .redis_client import redis_wrapper
import os

async def check_rate_limit(request: Request):
    settings = get_settings()
    # Disabled in tests via env RATE_LIMIT_ENABLED=false or settings
    if os.getenv("RATE_LIMIT_ENABLED", "").lower() == "false":
        return
    if not settings.rate_limit_enabled:
        return
    # Only limit SOS POST
    if request.method != "POST" or "/sos" not in request.url.path:
        return
    ip = request.client.host if request.client else "unknown"
    key = f"rl:{ip}"
    count = await redis_wrapper.incr_rate(key, settings.rate_limit_window_s)
    if count > settings.rate_limit_requests:
        raise HTTPException(status_code=429, detail="Rate limit exceeded")

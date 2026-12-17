import secrets
import time
from collections import defaultdict, deque

from fastapi import Header, HTTPException, Request, status

from ..config import get_settings


def require_api_key(x_api_key: str | None = Header(default=None)):
    expected = get_settings().api_key
    if expected and not (x_api_key and secrets.compare_digest(x_api_key, expected)):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or missing API key", headers={"WWW-Authenticate": "ApiKey"})


class RateLimiter:
    """Small sliding-window limiter per client IP (single-instance; use Redis/gateway when scaled out)."""

    def __init__(self, max_requests: int, window_s: int):
        self.max, self.window = max_requests, window_s
        self.hits: dict[str, deque] = defaultdict(deque)

    def __call__(self, request: Request):
        ip = request.client.host if request.client else "unknown"
        now = time.monotonic()
        q = self.hits[ip]
        while q and now - q[0] > self.window:
            q.popleft()
        if len(q) >= self.max:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many requests, slow down.")
        q.append(now)


upload_limiter = RateLimiter(max_requests=60, window_s=60)

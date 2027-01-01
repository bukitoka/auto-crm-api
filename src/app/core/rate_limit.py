"""In-memory sliding-window limiters: sign-in attempts, AI calls and outgoing mail.

State lives in the process, which is correct while the API runs as one container.
Put the limit in a shared store (Redis) before scaling to several replicas.
"""

import ipaddress
import secrets
import time
from collections import defaultdict, deque
from collections.abc import Callable

from fastapi import Request, status

from app.core.config import settings
from app.core.exceptions import AppError


class TooManyRequestsError(AppError):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    default_message = "Too many attempts. Try again later"


def client_ip(request: Request) -> str:
    """The caller's address. Only our web app, proving it with the shared secret, may
    say it is calling for someone else."""
    secret = settings.web_proxy_secret
    if secret and secrets.compare_digest(
        request.headers.get("x-proxy-secret", "").encode(), secret.encode()
    ):
        try:
            return str(ipaddress.ip_address(request.headers.get("x-client-ip", "")))
        except ValueError:
            pass
    return request.client.host if request.client else "unknown"


class RateLimiter:
    def __init__(self, name: str, limit: Callable[[], int], window_seconds: int) -> None:
        self.name = name
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def reset(self) -> None:
        self._hits.clear()

    async def __call__(self, request: Request) -> None:
        client = client_ip(request)
        self.check(client)
        self.record(client)

    def check(self, key: str) -> None:
        """Refuse when `key` already has as many hits in the window as the limit."""
        limit = self.limit()
        if limit > 0 and len(self._recent(key)) >= limit:
            raise TooManyRequestsError()

    def record(self, key: str) -> None:
        if self.limit() <= 0:
            return
        hits = self._recent(key)
        hits.append(time.monotonic())
        self._hits[key] = hits
        if len(self._hits) > 10_000:  # drop idle keys so the table cannot grow forever
            now = hits[-1]
            for idle in [k for k, v in self._hits.items() if not v or now - v[-1] > self.window]:
                del self._hits[idle]

    def clear(self, key: str) -> None:
        self._hits.pop(key, None)

    def _recent(self, key: str) -> deque[float]:
        hits = self._hits.get(key, deque())
        now = time.monotonic()
        while hits and now - hits[0] > self.window:
            hits.popleft()
        return hits


login_limiter = RateLimiter("login", lambda: settings.login_attempts_per_minute, 60)
setup_limiter = RateLimiter("setup", lambda: settings.login_attempts_per_minute, 60)
account_limiter = RateLimiter("account", lambda: settings.login_failures_per_account, 15 * 60)
ai_limiter = RateLimiter("ai", lambda: settings.ai_requests_per_minute, 60)
email_limiter = RateLimiter("email", lambda: settings.emails_per_minute, 60)
chat_start_limiter = RateLimiter("chat start", lambda: settings.chats_per_10_minutes, 10 * 60)
chat_message_limiter = RateLimiter("chat", lambda: settings.chat_messages_per_minute, 60)
LIMITERS = (
    chat_start_limiter,
    chat_message_limiter,
    login_limiter,
    setup_limiter,
    account_limiter,
    ai_limiter,
    email_limiter,
)

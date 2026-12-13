"""Request-level protections: security headers, a host allowlist and per-user rate limits.

The middlewares are pure ASGI (not BaseHTTPMiddleware) so streamed answers are never buffered.
"""

from fastapi import HTTPException, Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# The API only ever answers with JSON, so its policy forbids everything. The web app's own policy is in
# web/nginx.conf (it must allow its own scripts and styles).
API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
HEALTH_PATHS = ("/api/health", "/api/health/ready")


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp, *, production: bool, docs: bool):
        self.app, self.production, self.docs = app, production, docs

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        # The interactive docs (development only) need scripts and styles of their own.
        skip_csp = self.docs and scope["path"].startswith(("/api/docs", "/api/openapi"))

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                present = {k.lower() for k, _ in headers}
                wanted = {
                    b"x-content-type-options": b"nosniff",
                    b"referrer-policy": b"no-referrer",
                    b"cache-control": b"no-store",  # answers and documents must not be kept by shared caches
                }
                if not skip_csp:
                    wanted[b"content-security-policy"] = API_CSP.encode()
                if self.production:
                    wanted[b"strict-transport-security"] = b"max-age=31536000; includeSubDomains"
                headers.extend((k, v) for k, v in wanted.items() if k not in present)
            await send(message)

        await self.app(scope, receive, send_with_headers)


def host_allowed(host: str, allowed: set[str]) -> bool:
    name = host.rsplit(":", 1)[0] if ":" in host and not host.endswith("]") else host
    name = name.lower()
    return any(name == a or (a.startswith("*.") and name.endswith(a[1:])) for a in allowed)


class HostAllowlistMiddleware:
    """Refuse requests whose Host header is not one of ours. The health routes are exempt: the platform's probes
    call the container by its own address."""

    def __init__(self, app: ASGIApp, *, hosts: set[str]):
        self.app, self.hosts = app, hosts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and self.hosts and scope["path"] not in HEALTH_PATHS:
            host = next((v.decode() for k, v in scope["headers"] if k == b"host"), "")
            if not host_allowed(host, self.hosts):
                await JSONResponse({"detail": "This address is not served here."}, 400)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def limit(request: Request, name: str, key: str, per: int, window_seconds: int = 60) -> None:
    """Count one request for `key`; a plain 429 with Retry-After once `per` were seen in the window."""
    if per > 0 and not request.app.state.limiter.allow(name, key, per, window_seconds):
        wait = "a minute" if window_seconds <= 60 else "a while"
        raise HTTPException(
            429,
            f"You're going a bit fast. Try again in {wait}.",
            headers={"Retry-After": str(window_seconds)},
        )

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from starlette.types import ASGIApp, Receive, Scope, Send

from api.backends import build_file_store, build_index, build_queue
from api.cache import AnswerCache, MemoryCache, RedisCache
from api.config import Settings, get_settings
from api.deps import OriginCheckMiddleware
from api.guards import HostAllowlistMiddleware, SecurityHeadersMiddleware
from api.index import IndexView
from api.models import ModelHub
from api.permissions import NotVisible
from api.ratelimit import MemoryRateLimiter, RateLimiter, RedisRateLimiter
from api.routes import admin, ask, auth, collections, conversations, documents, health, insights, me
from api.routes import settings as settings_routes
from api.security import SecretBox, hash_password, make_hasher
from api.settings_store import SettingsStore, default_retrieval
from core import telemetry
from core.files import FileStore
from core.settings import RetrievalSettings
from db.queue import JobQueue


class RequestContextMiddleware:
    """A root span and a request id (the trace id when tracing is on) for every request.

    Pure ASGI, not BaseHTTPMiddleware, so streamed answers are not buffered. The span carries the method and
    status only: never the path's ids, the query string, or any text."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        with telemetry.span("http.request", method=scope["method"]) as span:
            rid = telemetry.new_request_id()
            token = telemetry.request_id.set(rid)

            async def send_with_id(message: Any) -> None:
                if message["type"] == "http.response.start":
                    message.setdefault("headers", []).append((b"x-request-id", rid.encode()))
                    span.set_attribute("http.status_code", message["status"])
                    if message["status"] >= 500:
                        telemetry.count("errors", code=f"http_{message['status']}")
                await send(message)

            try:
                await self.app(scope, receive, send_with_id)
            finally:
                telemetry.request_id.reset(token)


def _default_limiter(settings: Settings) -> RateLimiter:
    if settings.app_env == "test":
        return MemoryRateLimiter()
    import redis

    return RedisRateLimiter(redis.Redis.from_url(settings.redis_url))


def _readiness_redis(settings: Settings) -> Any:
    """A Redis client for /api/health/ready only (short timeouts, so a dead Redis answers quickly). None in tests."""
    if settings.app_env == "test" or not settings.redis_url:
        return None
    import redis

    return redis.Redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=2)


def _default_cache(settings: Settings) -> AnswerCache:
    if settings.app_env == "test":
        return MemoryCache()
    import redis

    return RedisCache(redis.Redis.from_url(settings.redis_url))


def create_app(
    settings: Settings | None = None,
    *,
    limiter: RateLimiter | None = None,
    clock: Callable[[], datetime] | None = None,
    file_store: FileStore | None = None,
    queue: JobQueue | None = None,
    index: IndexView | None = None,
    models: ModelHub | None = None,
    cache: AnswerCache | None = None,
    retrieval: RetrievalSettings | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    settings.check_startup()
    if settings.app_env != "test":
        telemetry.configure_logging()
        telemetry.setup("retriv-api")
    app = FastAPI(
        title="Retriv",
        docs_url=None if settings.is_production else "/api/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/api/openapi.json",
    )
    app.state.settings = settings
    app.state.engine = create_engine(settings.database_url, pool_pre_ping=True)
    app.state.sessionmaker = sessionmaker(app.state.engine, expire_on_commit=False)
    app.state.hasher = make_hasher(settings)
    app.state.dummy_hash = hash_password(app.state.hasher, "not a real password")
    app.state.box = SecretBox(settings.totp_encryption_key)
    app.state.redis = _readiness_redis(settings)
    app.state.limiter = limiter or _default_limiter(settings)
    app.state.clock = clock or (lambda: datetime.now(UTC))
    app.state.file_store = file_store or build_file_store(settings)
    # Admin-changed settings live in the database; `retrieval` pins them for tests.
    app.state.settings_store = SettingsStore(
        app.state.sessionmaker,
        fixed=retrieval,
        defaults=default_retrieval(settings.embedder_name, settings.answerer_name),
    )
    app.state.index = index or build_index(
        settings, lambda: app.state.settings_store.retrieval.embedding_dim, app.state.sessionmaker
    )
    app.state.models = models or ModelHub(settings)
    app.state.cache = cache or _default_cache(settings)
    app.state.queue = queue or build_queue(settings, app.state.sessionmaker, app.state.clock)

    app.add_middleware(OriginCheckMiddleware)
    app.add_middleware(HostAllowlistMiddleware, hosts=settings.hosts)
    app.add_middleware(RequestContextMiddleware)
    # Outermost, so even a refused request carries the security headers.
    app.add_middleware(SecurityHeadersMiddleware, production=settings.is_production, docs=not settings.is_production)

    @app.exception_handler(NotVisible)
    async def _not_visible(_: Request, __: NotVisible) -> JSONResponse:
        return JSONResponse({"detail": "Not found."}, status_code=404)

    for router in (
        health.router,
        auth.router,
        me.router,
        admin.router,
        insights.router,
        collections.router,
        documents.router,
        ask.router,
        conversations.router,
        settings_routes.router,
    ):
        app.include_router(router, prefix="/api")
    return app


app = create_app()

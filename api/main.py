from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api.cache import AnswerCache, MemoryCache, RedisCache
from api.config import Settings, get_settings
from api.deps import OriginCheckMiddleware
from api.index import IndexView, LocalFileIndex
from api.models import ModelHub
from api.permissions import NotVisible
from api.ratelimit import MemoryRateLimiter, RateLimiter, RedisRateLimiter
from api.routes import admin, ask, auth, collections, conversations, documents, health, insights, me
from api.routes import settings as settings_routes
from api.security import SecretBox, hash_password, make_hasher
from api.settings_store import SettingsStore, default_retrieval
from core.files import FileStore, LocalFileStore
from core.settings import RetrievalSettings
from db.queue import JobQueue, PostgresJobQueue


def _default_limiter(settings: Settings) -> RateLimiter:
    if settings.app_env == "test":
        return MemoryRateLimiter()
    import redis

    return RedisRateLimiter(redis.Redis.from_url(settings.redis_url))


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
    app.state.limiter = limiter or _default_limiter(settings)
    app.state.clock = clock or (lambda: datetime.now(UTC))
    app.state.file_store = file_store or LocalFileStore(settings.file_store_dir)
    # Admin-changed settings live in the database; `retrieval` pins them for tests.
    app.state.settings_store = SettingsStore(
        app.state.sessionmaker,
        fixed=retrieval,
        defaults=default_retrieval(settings.embedder_name, settings.answerer_name),
    )
    app.state.index = index or LocalFileIndex(
        settings.index_dir, lambda: app.state.settings_store.retrieval.embedding_dim
    )
    app.state.models = models or ModelHub(settings)
    app.state.cache = cache or _default_cache(settings)
    app.state.queue = queue or PostgresJobQueue(app.state.sessionmaker, app.state.clock)

    app.add_middleware(OriginCheckMiddleware)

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

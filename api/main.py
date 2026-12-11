from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api.config import Settings, get_settings
from api.deps import OriginCheckMiddleware
from api.permissions import NotVisible
from api.ratelimit import MemoryRateLimiter, RateLimiter, RedisRateLimiter
from api.routes import admin, auth, collections, health, me
from api.security import SecretBox, hash_password, make_hasher


def _default_limiter(settings: Settings) -> RateLimiter:
    if settings.app_env == "test":
        return MemoryRateLimiter()
    import redis

    return RedisRateLimiter(redis.Redis.from_url(settings.redis_url))


def create_app(
    settings: Settings | None = None,
    *,
    limiter: RateLimiter | None = None,
    clock: Callable[[], datetime] | None = None,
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

    app.add_middleware(OriginCheckMiddleware)

    @app.exception_handler(NotVisible)
    async def _not_visible(_: Request, __: NotVisible) -> JSONResponse:
        return JSONResponse({"detail": "Not found."}, status_code=404)

    for router in (health.router, auth.router, me.router, admin.router, collections.router):
        app.include_router(router, prefix="/api")
    return app


app = create_app()

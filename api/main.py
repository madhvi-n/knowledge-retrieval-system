from fastapi import FastAPI

from api.config import get_settings
from api.routes import health


def create_app() -> FastAPI:
    settings = get_settings()
    settings.check_production()
    app = FastAPI(
        title="Retriv",
        docs_url=None if settings.is_production else "/api/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/api/openapi.json",
    )
    app.include_router(health.router, prefix="/api")
    return app


app = create_app()

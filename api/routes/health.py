import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from core.parsing.detect import SUPPORTED_TEXT

log = logging.getLogger(__name__)
router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    """Liveness: cheap, touches nothing. Platforms probe it often."""
    return {"status": "ok"}


@router.get("/health/ready")
def ready(request: Request) -> JSONResponse:
    """Readiness: can this instance do its job? Asks Postgres and Redis one trivial question each. Answers 503 if
    either fails. Only "ok" or "failed" is returned, never the error, so a probe learns nothing it should not."""
    state = request.app.state
    checks: dict[str, str] = {}
    try:
        with state.sessionmaker() as db:
            db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as error:
        log.warning("readiness: database check failed (%s)", type(error).__name__)
        checks["database"] = "failed"
    if state.redis is None:  # tests and local runs without Redis
        checks["redis"] = "not used"
    else:
        try:
            state.redis.ping()
            checks["redis"] = "ok"
        except Exception as error:
            log.warning("readiness: redis check failed (%s)", type(error).__name__)
            checks["redis"] = "failed"
    good = all(v in ("ok", "not used") for v in checks.values())
    return JSONResponse({"status": "ok" if good else "unavailable", "checks": checks}, status_code=200 if good else 503)


@router.get("/public-config")
def public_config(request: Request) -> dict[str, Any]:
    """What the sign-in and cookie pages need before anyone is signed in. Nothing secret: the PostHog project key is
    public by design. `analytics` is null unless an operator configured it, and then the page asks before loading it.
    `stand_in_model` is true when a production deployment answers with the offline stand-in rather than a real model."""
    cfg = request.app.state.settings
    analytics = {"key": cfg.posthog_key, "host": cfg.posthog_host.rstrip("/")} if cfg.posthog_key else None
    return {
        "analytics": analytics,
        "organisation": cfg.organisation_name or None,
        "contact": cfg.cookie_policy_contact or None,
        "policy": {"version": cfg.cookie_policy_version, "updated": cfg.cookie_policy_updated or None},
        "stand_in_model": cfg.stand_in_model,
        "uploads": {"max_files": cfg.max_files_per_upload, "max_mb": cfg.max_upload_mb, "supported": SUPPORTED_TEXT},
    }

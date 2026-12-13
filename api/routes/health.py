from typing import Any

from fastapi import APIRouter, Request

from core.parsing.detect import SUPPORTED_TEXT

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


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

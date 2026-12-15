"""Request dependencies: database session, the signed-in user, CSRF and role checks."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from urllib.parse import urlparse

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session as DbSession
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from api.auth import load_session
from api.permissions import has_role
from api.security import csrf_token, same_secret
from core import telemetry
from db.models import User

COOKIE = "retriv_session"
CSRF_HEADER = "x-csrf-token"
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}

SIGN_IN_AGAIN = "Your session ended. Sign in again."


def get_db(request: Request) -> Iterator[DbSession]:
    with request.app.state.sessionmaker() as db:
        yield db


def now_utc(request: Request) -> datetime:
    now: datetime = request.app.state.clock()
    return now


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@dataclass
class Auth:
    user: User
    session_id: str
    csrf: str


def _authenticate(request: Request, db: DbSession, *, allow_password_change: bool) -> Auth:
    settings = request.app.state.settings
    raw = request.cookies.get(COOKIE)
    with telemetry.span("auth"):
        loaded = load_session(db, settings, raw, now_utc(request)) if raw else None
    if loaded is None:
        raise HTTPException(401, SIGN_IN_AGAIN if raw else "Sign in to continue.")
    session, user = loaded
    expected = csrf_token(settings.secret_key, session.id)
    if request.method in UNSAFE and not same_secret(request.headers.get(CSRF_HEADER, ""), expected):
        raise HTTPException(403, "Your request could not be verified. Reload the page and try again.")
    if user.must_change_password and not allow_password_change:
        raise HTTPException(
            403, detail={"code": "password_change_required", "message": "Choose a new password to continue."}
        )
    return Auth(user, session.id, expected)


def current_user(request: Request, db: Annotated[DbSession, Depends(get_db)]) -> Auth:
    return _authenticate(request, db, allow_password_change=False)


def current_user_any_state(request: Request, db: Annotated[DbSession, Depends(get_db)]) -> Auth:
    """For the few routes a user may call before they have set a new password."""
    return _authenticate(request, db, allow_password_change=True)


def require_role(minimum: str) -> Callable[..., Auth]:
    def dependency(request: Request, auth: Annotated[Auth, Depends(current_user)]) -> Auth:
        if not has_role(auth.user, minimum):
            raise HTTPException(403, "You don't have permission to do that.")
        if minimum == "admin" and request.app.state.settings.require_admin_totp and not auth.user.totp_enabled:
            raise HTTPException(
                403,
                detail={
                    "code": "two_step_required",
                    "message": "Turn on two-step codes on your Account page to use the admin pages.",
                },
            )
        return auth

    return dependency


Reader = Annotated[Auth, Depends(require_role("reader"))]
Editor = Annotated[Auth, Depends(require_role("editor"))]
Admin = Annotated[Auth, Depends(require_role("admin"))]
Db = Annotated[DbSession, Depends(get_db)]


class OriginCheckMiddleware(BaseHTTPMiddleware):
    """Refuse state-changing browser requests that come from another site."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.method in UNSAFE and request.url.path.startswith("/api/"):
            extra: set[str] = request.app.state.settings.origins
            origin = request.headers.get("origin")
            allowed = origin is not None and origin.rstrip("/") in extra
            if not allowed:
                site = request.headers.get("sec-fetch-site")
                same_origin = origin is None or urlparse(origin).netloc == request.headers.get("host")
                if site in {"cross-site", "same-site"} or not same_origin:
                    return JSONResponse({"detail": "This request came from another site and was blocked."}, 403)
        return await call_next(request)


def not_found() -> HTTPException:
    return HTTPException(404, "Not found.")

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select

from api import totp
from api.audit import audit
from api.auth import (
    AuthFailed,
    authenticate,
    consume_link,
    create_session,
    end_sessions,
)
from api.deps import (
    COOKIE,
    Auth,
    Db,
    client_ip,
    current_user,
    current_user_any_state,
    now_utc,
)
from api.schemas import (
    CodeIn,
    LoginIn,
    PasswordChangeIn,
    PasswordIn,
    SetPasswordIn,
    UserOut,
)
from api.security import (
    csrf_token,
    hash_password,
    password_problems,
    sha256_hex,
    verify_password,
)
from db.models import Session as SessionRow
from db.models import User

router = APIRouter(prefix="/auth")

GENERIC_LOGIN_ERROR = "Email or password is incorrect."


def _problems(user: User, password: str) -> list[str]:
    return password_problems(password, email=user.email, name=user.name)


def _start_session(request: Request, db: Db, response: Response, user: User) -> str:
    settings = request.app.state.settings
    raw = create_session(
        db, settings, user, ip=client_ip(request), user_agent=request.headers.get("user-agent"), now=now_utc(request)
    )
    response.set_cookie(COOKIE, raw, httponly=True, secure=settings.cookie_secure, samesite="strict", path="/")
    return csrf_token(settings.secret_key, sha256_hex(raw))


def _too_many(request: Request, name: str) -> None:
    s = request.app.state.settings
    if not request.app.state.limiter.allow(name, client_ip(request) or "?", s.login_attempts_per_minute, 60):
        raise HTTPException(429, "Too many attempts. Wait a minute and try again.")


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Db) -> dict[str, object]:
    _too_many(request, "login")
    st = request.app.state
    try:
        outcome = authenticate(
            db,
            settings=st.settings,
            hasher=st.hasher,
            dummy_hash=st.dummy_hash,
            box=st.box,
            email=body.email,
            password=body.password,
            code=body.code,
            ip=client_ip(request),
            now=now_utc(request),
        )
    except AuthFailed:
        raise HTTPException(401, GENERIC_LOGIN_ERROR) from None
    if outcome.needs_code or outcome.user is None:
        return {"needs_code": True}
    csrf = _start_session(request, db, response, outcome.user)
    return {"user": UserOut.model_validate(outcome.user, from_attributes=True), "csrf_token": csrf}


@router.post("/logout", status_code=204)
def logout(
    auth: Annotated[Auth, Depends(current_user_any_state)], db: Db, response: Response, request: Request
) -> None:
    row = db.get(SessionRow, auth.session_id)
    if row:
        db.delete(row)
    audit(db, "logout", user_id=auth.user.id, ip=client_ip(request))
    db.commit()
    response.delete_cookie(COOKIE, path="/")


@router.post("/password")
def change_password(
    body: PasswordChangeIn,
    auth: Annotated[Auth, Depends(current_user_any_state)],
    db: Db,
    request: Request,
    response: Response,
) -> dict[str, object]:
    user = db.get(User, auth.user.id, with_for_update=True)
    assert user is not None
    if not user.password_hash or not verify_password(
        request.app.state.hasher, user.password_hash, body.current_password
    ):
        raise HTTPException(400, "Your current password is incorrect.")
    problems = _problems(user, body.new_password)
    if body.new_password == body.current_password:
        problems.append("Choose a password you haven't used for this account.")
    if problems:
        raise HTTPException(422, " ".join(problems))
    user.password_hash = hash_password(request.app.state.hasher, body.new_password)
    user.must_change_password = False
    end_sessions(db, user.id)
    audit(db, "password_changed", user_id=user.id, ip=client_ip(request))
    db.commit()
    csrf = _start_session(request, db, response, user)  # the current device stays signed in
    return {"csrf_token": csrf}


@router.post("/set-password", status_code=204)
def set_password(body: SetPasswordIn, request: Request, db: Db) -> None:
    """Finish a setup or reset link: choose a password. The user then signs in as usual."""
    _too_many(request, "set-password")
    user = consume_link(db, body.token, now_utc(request))
    if user is None:
        raise HTTPException(400, "This link is invalid or has expired. Ask an admin for a new one.")
    problems = _problems(user, body.new_password)
    if problems:
        db.rollback()  # the link stays usable so the user can try another password
        raise HTTPException(422, " ".join(problems))
    user.password_hash = hash_password(request.app.state.hasher, body.new_password)
    user.must_change_password = False
    user.failed_logins, user.locked_until = 0, None
    end_sessions(db, user.id)
    audit(db, "password_set", user_id=user.id, ip=client_ip(request))
    db.commit()


@router.post("/totp/setup")
def totp_setup(auth: Annotated[Auth, Depends(current_user)], db: Db, request: Request) -> dict[str, str]:
    user = db.get(User, auth.user.id, with_for_update=True)
    assert user is not None
    if user.totp_enabled:
        raise HTTPException(409, "Two-step codes are already on. Turn them off first to set up again.")
    secret = totp.new_secret()
    user.totp_secret = request.app.state.box.encrypt(secret)
    db.commit()
    return {"secret": secret, "otpauth_uri": totp.provisioning_uri(secret, user.email)}


@router.post("/totp/confirm", status_code=204)
def totp_confirm(body: CodeIn, auth: Annotated[Auth, Depends(current_user)], db: Db, request: Request) -> None:
    user = db.get(User, auth.user.id, with_for_update=True)
    assert user is not None
    if user.totp_enabled or not user.totp_secret:
        raise HTTPException(409, "Start setup first.")
    secret = request.app.state.box.decrypt(user.totp_secret)
    step = totp.check_code(secret, body.code, None, now_utc(request).timestamp())
    if step is None:
        raise HTTPException(400, "That code didn't match. Check the code in your app and try again.")
    user.totp_enabled, user.totp_last_step = True, step
    audit(db, "totp_enabled", user_id=user.id, ip=client_ip(request))
    db.commit()


@router.delete("/totp", status_code=204)
def totp_disable(body: PasswordIn, auth: Annotated[Auth, Depends(current_user)], db: Db, request: Request) -> None:
    user = db.get(User, auth.user.id, with_for_update=True)
    assert user is not None
    if not user.password_hash or not verify_password(request.app.state.hasher, user.password_hash, body.password):
        raise HTTPException(400, "Your password is incorrect.")
    user.totp_secret, user.totp_enabled, user.totp_last_step = None, False, None
    audit(db, "totp_disabled", user_id=user.id, ip=client_ip(request))
    db.commit()


@router.get("/sessions")
def list_sessions(auth: Annotated[Auth, Depends(current_user)], db: Db) -> list[dict[str, object]]:
    rows = db.scalars(
        select(SessionRow).where(SessionRow.user_id == auth.user.id).order_by(SessionRow.created_at.desc())
    ).all()
    return [
        {
            "id": r.id,
            "created_at": r.created_at,
            "last_seen_at": r.last_seen_at,
            "ip": r.ip,
            "user_agent": r.user_agent,
            "current": r.id == auth.session_id,
        }
        for r in rows
    ]


@router.delete("/sessions/{session_id}", status_code=204)
def end_session(session_id: str, auth: Annotated[Auth, Depends(current_user)], db: Db, request: Request) -> None:
    row = db.get(SessionRow, session_id)
    if row is None or row.user_id != auth.user.id:
        raise HTTPException(404, "Not found.")
    db.delete(row)
    audit(db, "session_ended", user_id=auth.user.id, ip=client_ip(request), details={"own_session": True})
    db.commit()

"""Sign-in, sessions and one-time links. No web code here, so it is easy to test."""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from argon2 import PasswordHasher
from sqlalchemy import select, update
from sqlalchemy.orm import Session as DbSession

from api import totp
from api.audit import audit
from api.config import Settings
from api.security import SecretBox, new_token, sha256_hex, verify_password
from db.models import PasswordReset, User
from db.models import Session as SessionRow

TOUCH_AFTER = timedelta(minutes=1)  # update last_seen_at at most this often


class AuthFailed(Exception):
    """Any sign-in failure. The caller shows one generic message for all of them."""


@dataclass
class LoginOutcome:
    user: User | None = None
    needs_code: bool = False


def authenticate(
    db: DbSession,
    *,
    settings: Settings,
    hasher: PasswordHasher,
    dummy_hash: str,
    box: SecretBox,
    email: str,
    password: str,
    code: str | None,
    ip: str | None,
    now: datetime,
) -> LoginOutcome:
    email = email.strip().lower()
    user = db.scalar(select(User).where(User.email == email).with_for_update())

    def fail(reason: str, who: User | None = None) -> AuthFailed:
        details: dict[str, str] = {"reason": reason}
        if who is None:
            # Not a known account: keep only a short fingerprint, so repeat attempts can be matched without storing
            # what was typed (people paste passwords into the email box, and this table cannot be pruned).
            details["email_sha256"] = sha256_hex(email)[:16]
        audit(db, "login_failed", user_id=who.id if who else None, ip=ip, details=details)
        db.commit()
        return AuthFailed()

    if user is None or user.disabled or user.password_hash is None:
        verify_password(hasher, dummy_hash, password)  # same work as a real check: no timing hint
        raise fail("unknown_or_disabled", user)

    if user.locked_until is not None:
        if user.locked_until > now:
            verify_password(hasher, dummy_hash, password)
            audit(db, "login_blocked_locked", user_id=user.id, ip=ip)
            db.commit()
            raise AuthFailed
        user.locked_until, user.failed_logins = None, 0  # the lock ran out

    def wrong(reason: str) -> AuthFailed:
        user.failed_logins += 1
        if user.failed_logins >= settings.lockout_failures:
            user.locked_until = now + timedelta(minutes=settings.lockout_minutes)
            user.failed_logins = 0
            audit(db, "account_locked", user_id=user.id, ip=ip, details={"minutes": settings.lockout_minutes})
        return fail(reason, user)

    if not verify_password(hasher, user.password_hash, password):
        raise wrong("wrong_password")

    if user.totp_enabled:
        if not code:
            return LoginOutcome(needs_code=True)  # password was right; ask for the code
        step = totp.check_code(box.decrypt(user.totp_secret or ""), code, user.totp_last_step, now.timestamp())
        if step is None:
            raise wrong("wrong_code")
        user.totp_last_step = step

    if hasher.check_needs_rehash(user.password_hash):
        user.password_hash = hasher.hash(password)
    user.failed_logins, user.locked_until, user.last_login_at = 0, None, now
    audit(db, "login_success", user_id=user.id, ip=ip)
    db.commit()
    return LoginOutcome(user=user)


def create_session(
    db: DbSession,
    settings: Settings,
    user: User,
    *,
    ip: str | None,
    user_agent: str | None,
    now: datetime,
) -> str:
    """Returns the cookie value. Only its SHA-256 is stored."""
    raw = new_token()
    db.add(
        SessionRow(
            id=sha256_hex(raw),
            user_id=user.id,
            created_at=now,
            last_seen_at=now,
            expires_at=now + timedelta(days=settings.session_absolute_days),
            ip=ip,
            user_agent=(user_agent or "")[:400] or None,
        )
    )
    db.commit()
    return raw


def load_session(db: DbSession, settings: Settings, raw: str, now: datetime) -> tuple[SessionRow, User] | None:
    row = db.get(SessionRow, sha256_hex(raw))
    if row is None:
        return None
    idle = timedelta(hours=settings.session_idle_hours)
    if row.expires_at <= now or row.last_seen_at + idle <= now:
        db.delete(row)
        db.commit()
        return None
    user = db.get(User, row.user_id)
    if user is None or user.disabled:
        return None
    if now - row.last_seen_at > TOUCH_AFTER:
        row.last_seen_at = now
        db.commit()
    return row, user


def end_sessions(db: DbSession, user_id: uuid.UUID, *, keep: str | None = None) -> int:
    rows = db.scalars(select(SessionRow).where(SessionRow.user_id == user_id)).all()
    ended = 0
    for row in rows:
        if row.id != keep:
            db.delete(row)
            ended += 1
    return ended


def issue_link(db: DbSession, settings: Settings, user: User, now: datetime) -> str:
    """A one-time setup or reset token. Older unused links for the user stop working."""
    db.execute(
        update(PasswordReset)
        .where(PasswordReset.user_id == user.id, PasswordReset.used_at.is_(None))
        .values(used_at=now)
    )
    raw = new_token()
    db.add(
        PasswordReset(
            token_hash=sha256_hex(raw), user_id=user.id, expires_at=now + timedelta(hours=settings.link_valid_hours)
        )
    )
    return raw


def consume_link(db: DbSession, raw: str, now: datetime) -> User | None:
    """Marks the link used and returns its user, or None if it is unknown, used or expired."""
    row = db.get(PasswordReset, sha256_hex(raw), with_for_update=True)
    if row is None or row.used_at is not None or row.expires_at <= now:
        return None
    user = db.get(User, row.user_id)
    if user is None or user.disabled:
        return None
    row.used_at = now
    return user

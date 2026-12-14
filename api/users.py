"""Command line for the first admin, and for the things an admin needs when the web app cannot help.

    python -m api.users create-admin --email you@example.com --name "Your Name"
    python -m api.users unlock --email you@example.com      # an account someone locked by guessing its password
    python -m api.users end-all-sessions                    # after a suspected compromise: everyone signs in again
    python -m api.users reencrypt-totp                      # after adding a new first key to TOTP_ENCRYPTION_KEY
    python -m api.users export-audit --since 2026-12-01     # the audit log as JSON lines, to keep elsewhere

The password is typed at a prompt, or read from standard input with --password-stdin (for automation that has no
terminal):

    printf '%s' "$PASSWORD" | python -m api.users create-admin --email ... --name ... --password-stdin

There is no default account and no way to pass a password as an argument or an environment variable.
"""

import argparse
import getpass
import json
import sys
from collections.abc import Iterator
from datetime import UTC, datetime

from argon2 import PasswordHasher
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DbSession

from api.audit import audit
from api.config import get_settings
from api.security import SecretBox, hash_password, make_hasher, password_problems
from db.models import AuditLog, User
from db.models import Session as SessionRow


class CreateAdminError(Exception):
    pass


def create_admin(db: DbSession, hasher: PasswordHasher, *, email: str, name: str, password: str) -> User:
    email = email.strip().lower()
    if not email or "@" not in email:
        raise CreateAdminError("Enter a valid email address.")
    problems = password_problems(password, email=email, name=name)
    if problems:
        raise CreateAdminError(" ".join(problems))
    if db.scalar(select(User.id).where(User.email == email)):
        raise CreateAdminError("A user with that email already exists.")
    user = User(
        email=email,
        name=name.strip(),
        role="admin",
        must_change_password=False,
        password_hash=hash_password(hasher, password),
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise CreateAdminError("A user with that email already exists.") from None
    audit(db, "user_created", target_type="user", target_id=user.id, details={"via": "cli", "role": "admin"})
    db.commit()
    return user


def unlock(db: DbSession, *, email: str) -> bool:
    """Clear a lockout. False when there is no such account."""
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if user is None:
        return False
    user.failed_logins, user.locked_until = 0, None
    audit(db, "account_unlocked", target_type="user", target_id=user.id, details={"via": "cli"})
    db.commit()
    return True


def end_all_sessions(db: DbSession) -> int:
    """Sign everyone out at once (session cookies are random tokens, so rotating SECRET_KEY does not do it)."""
    ended = db.query(SessionRow).delete()
    audit(db, "all_sessions_ended", details={"via": "cli", "sessions": ended})
    db.commit()
    return ended


def reencrypt_totp(db: DbSession, box: SecretBox) -> int:
    """Rewrite every stored two-step secret with the first key of TOTP_ENCRYPTION_KEY."""
    count = 0
    for user in db.scalars(select(User).where(User.totp_secret.is_not(None))):
        user.totp_secret = box.reencrypt(user.totp_secret or "")
        count += 1
    audit(db, "totp_keys_rotated", details={"via": "cli", "secrets": count})
    db.commit()
    return count


def export_audit(db: DbSession, *, since: datetime | None = None) -> Iterator[str]:
    """The audit log, oldest first, as JSON lines. The table cannot be pruned, so a copy kept off this machine (by a
    scheduled `export-audit --since <last run>`) is what survives losing it."""
    query = select(AuditLog).order_by(AuditLog.created_at, AuditLog.id)
    if since is not None:
        query = query.where(AuditLog.created_at >= since)
    for row in db.scalars(query.execution_options(yield_per=500)):
        yield json.dumps(
            {
                "id": str(row.id),
                "at": row.created_at.isoformat(),
                "user_id": str(row.user_id) if row.user_id else None,
                "action": row.action,
                "target_type": row.target_type,
                "target_id": row.target_id,
                "ip": row.ip,
                "details": row.details,
            },
            sort_keys=True,
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m api.users")
    sub = parser.add_subparsers(dest="command", required=True)
    cmd = sub.add_parser("create-admin", help="create an admin account")
    cmd.add_argument("--email", required=True)
    cmd.add_argument("--name", required=True)
    cmd.add_argument("--password-stdin", action="store_true", help="read the password from standard input")
    unlock_cmd = sub.add_parser("unlock", help="clear the lockout on an account")
    unlock_cmd.add_argument("--email", required=True)
    sub.add_parser("end-all-sessions", help="sign everyone out")
    sub.add_parser("reencrypt-totp", help="re-encrypt every two-step secret with the first TOTP_ENCRYPTION_KEY")
    export_cmd = sub.add_parser("export-audit", help="print the audit log as JSON lines")
    export_cmd.add_argument("--since", help="only rows from this date or time on (ISO 8601, UTC if no zone)")
    args = parser.parse_args(argv)

    if args.command != "create-admin":
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker

        settings = get_settings()
        with sessionmaker(create_engine(settings.database_url))() as db:
            if args.command == "unlock":
                if not unlock(db, email=args.email):
                    print("No account with that email.", file=sys.stderr)
                    return 1
                print(f"Unlocked {args.email.strip().lower()}.")
            elif args.command == "export-audit":
                since = datetime.fromisoformat(args.since).replace(tzinfo=UTC) if args.since else None
                for line in export_audit(db, since=since):
                    print(line)
            elif args.command == "end-all-sessions":
                print(f"Ended {end_all_sessions(db)} sessions. Everyone must sign in again.")
            else:
                print(f"Re-encrypted {reencrypt_totp(db, SecretBox(settings.totp_encryption_key))} two-step secrets.")
        return 0

    if args.password_stdin:
        password = sys.stdin.read().rstrip("\r\n")
    else:
        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Repeat password: "):
            print("The passwords don't match.", file=sys.stderr)
            return 1

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    settings = get_settings()
    with sessionmaker(create_engine(settings.database_url))() as db:
        try:
            created = create_admin(db, make_hasher(settings), email=args.email, name=args.name, password=password)
            email = created.email  # read while the session is still open
        except CreateAdminError as err:
            print(err, file=sys.stderr)
            return 1
    print(f"Created admin {email}. Sign in with that email and the password you just typed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

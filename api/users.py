"""Command line for the first admin.

    python -m api.users create-admin --email you@example.com --name "Your Name"

The password is typed at a prompt, or read from standard input with --password-stdin (for automation that has no
terminal):

    printf '%s' "$PASSWORD" | python -m api.users create-admin --email ... --name ... --password-stdin

There is no default account and no way to pass a password as an argument or an environment variable.
"""

import argparse
import getpass
import sys

from argon2 import PasswordHasher
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DbSession

from api.audit import audit
from api.config import get_settings
from api.security import hash_password, make_hasher, password_problems
from db.models import User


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m api.users")
    sub = parser.add_subparsers(dest="command", required=True)
    cmd = sub.add_parser("create-admin", help="create an admin account")
    cmd.add_argument("--email", required=True)
    cmd.add_argument("--name", required=True)
    cmd.add_argument("--password-stdin", action="store_true", help="read the password from standard input")
    args = parser.parse_args(argv)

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

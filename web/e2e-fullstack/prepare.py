"""Create a clean database for the full-stack browser test: schema, a collection and four people.

Run from the repo root: python web/e2e-fullstack/prepare.py
The passwords here exist only in this throwaway test database.
"""

import os
import subprocess
import sys

import psycopg
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from api.config import Settings
from api.security import hash_password, make_hasher
from db.models import Collection, CollectionAccess, User

URL = os.environ["E2E_DATABASE_URL"]
PASSWORD = "e2e correct horse battery"
PEOPLE = [
    ("admin@example.com", "Ada Admin", "admin"),
    ("editor@example.com", "Eddie Editor", "editor"),
    ("reader@example.com", "Rita Reader", "reader"),  # can read the collection
    ("outsider@example.com", "Otto Outsider", "reader"),  # can read nothing
]


def ensure_database() -> None:
    u = make_url(URL)
    admin = u.set(drivername="postgresql", database="postgres").render_as_string(hide_password=False)
    with psycopg.connect(admin, autocommit=True) as c:
        if not c.execute("select 1 from pg_database where datname = %s", (u.database,)).fetchone():
            c.execute(f'create database "{u.database}"')


def main() -> None:
    ensure_database()
    engine = create_engine(URL)
    with engine.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], check=True, env={**os.environ, "DATABASE_URL": URL}
    )
    settings = Settings(database_url=URL, app_env="test", argon2_memory_kib=1024, argon2_time_cost=1)
    hasher = make_hasher(settings)
    with sessionmaker(engine)() as db:
        users = {}
        for email, name, role in PEOPLE:
            u = User(
                email=email,
                name=name,
                role=role,
                password_hash=hash_password(hasher, PASSWORD),
                must_change_password=False,
            )
            db.add(u)
            users[email] = u
        db.flush()
        handbook = Collection(name="Handbook", created_by=users["admin@example.com"].id)
        db.add(handbook)
        db.flush()
        db.add(CollectionAccess(collection_id=handbook.id, user_id=users["editor@example.com"].id, level="edit"))
        db.add(CollectionAccess(collection_id=handbook.id, user_id=users["reader@example.com"].id, level="read"))
        db.commit()
    print("database ready")


if __name__ == "__main__":
    main()

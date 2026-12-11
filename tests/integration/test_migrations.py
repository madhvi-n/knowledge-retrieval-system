"""Run the migration against a real Postgres (TEST_DATABASE_URL)."""

import os
import subprocess
import sys

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError

from db.models import Base


def _alembic(url: str, *args: str) -> None:
    env = {**os.environ, "DATABASE_URL": url}
    subprocess.run([sys.executable, "-m", "alembic", *args], check=True, env=env)


@pytest.fixture()
def engine(database_url: str):
    eng = create_engine(database_url)
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    yield eng
    eng.dispose()


def test_upgrade_creates_every_model_table(engine, database_url: str) -> None:
    _alembic(database_url, "upgrade", "head")
    assert set(Base.metadata.tables) <= set(inspect(engine).get_table_names())


def test_downgrade_then_upgrade(engine, database_url: str) -> None:
    _alembic(database_url, "upgrade", "head")
    _alembic(database_url, "downgrade", "base")
    _alembic(database_url, "upgrade", "head")


def test_models_match_migration(engine, database_url: str) -> None:
    """`alembic check` fails if the models drifted from the migrations."""
    _alembic(database_url, "upgrade", "head")
    _alembic(database_url, "check")


def test_audit_log_is_insert_only(engine, database_url: str) -> None:
    _alembic(database_url, "upgrade", "head")
    with engine.begin() as c:
        c.execute(text("INSERT INTO audit_log (id, action) VALUES (gen_random_uuid(), 'login')"))
    with pytest.raises(DBAPIError, match="insert-only"), engine.begin() as c:
        c.execute(text("UPDATE audit_log SET action = 'x'"))
    with pytest.raises(DBAPIError, match="insert-only"), engine.begin() as c:
        c.execute(text("DELETE FROM audit_log"))

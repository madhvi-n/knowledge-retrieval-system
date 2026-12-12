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


def test_two_replicas_migrating_at_once_take_turns(engine, database_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Both start on an empty database at the same moment; neither fails and the schema ends up complete."""
    import threading

    from db import migrate

    monkeypatch.setenv("DATABASE_URL", database_url)
    from api.config import get_settings

    get_settings.cache_clear()
    errors: list[BaseException] = []

    def run() -> None:
        try:
            migrate.upgrade(database_url)
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=run) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    get_settings.cache_clear()
    assert errors == []
    assert set(Base.metadata.tables) <= set(inspect(engine).get_table_names())
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM alembic_version")).scalar() == 1


def test_the_migration_command_reports_failure_without_the_connection_string(monkeypatch: pytest.MonkeyPatch) -> None:
    secret_url = "postgresql+psycopg://user:hunter2@127.0.0.1:1/nope"
    result = subprocess.run(
        [sys.executable, "-m", "db.migrate"],
        env={**os.environ, "DATABASE_URL": secret_url},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1 and "migration_failed" in result.stderr
    assert "hunter2" not in result.stdout + result.stderr

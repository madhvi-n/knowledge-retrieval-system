"""The audit trail holds even against the login the running app uses."""

import os
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from db import migrate
from db.roles import RUNTIME_ROLE

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL is not set")


@pytest.fixture()
def database() -> str:
    """An empty database of its own, migrated as the owner with the runtime login set up."""
    assert URL
    admin = create_engine(URL, isolation_level="AUTOCOMMIT")
    name = f"audit_role_{uuid.uuid4().hex[:8]}"
    with admin.connect() as c:
        c.execute(text(f'CREATE DATABASE "{name}"'))
    url = make_url(URL).set(database=name).render_as_string(hide_password=False)
    migrate.upgrade(url, runtime_password="a-test-password-for-the-runtime-login")
    yield url
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
    admin.dispose()


def runtime_engine(owner_url: str):  # type: ignore[no-untyped-def]
    url = make_url(owner_url).set(username=RUNTIME_ROLE, password="a-test-password-for-the-runtime-login")
    return create_engine(url)


def refused(engine, sql: str) -> bool:  # type: ignore[no-untyped-def]
    try:
        with engine.begin() as c:
            c.execute(text(sql))
    except DBAPIError:
        return True
    return False


def test_the_runtime_login_can_append_to_the_audit_log_but_not_change_or_erase_it(database: str) -> None:
    engine = runtime_engine(database)
    with engine.begin() as c:
        c.execute(text("INSERT INTO audit_log (id, action) VALUES (gen_random_uuid(), 'probe')"))
        assert c.execute(text("SELECT count(*) FROM audit_log")).scalar_one() == 1
    assert refused(engine, "UPDATE audit_log SET action = 'x'")
    assert refused(engine, "DELETE FROM audit_log")
    assert refused(engine, "TRUNCATE audit_log")
    assert refused(engine, "DROP TRIGGER audit_log_no_change ON audit_log")
    assert refused(engine, "DROP TRIGGER audit_log_no_truncate ON audit_log")
    assert refused(engine, "ALTER TABLE audit_log DISABLE TRIGGER ALL")
    assert refused(engine, "DROP TABLE audit_log")


def test_even_the_owner_cannot_truncate_it(database: str) -> None:
    owner = create_engine(database)
    with owner.begin() as c:
        c.execute(text("INSERT INTO audit_log (id, action) VALUES (gen_random_uuid(), 'probe')"))
    assert refused(owner, "TRUNCATE audit_log")


def test_the_runtime_login_runs_the_app_but_is_not_privileged(database: str) -> None:
    engine = runtime_engine(database)
    with engine.begin() as c:
        c.execute(text("SELECT count(*) FROM users"))
        row = c.execute(text("SELECT rolsuper, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname = current_user"))
        assert tuple(row.one()) == (False, False, False)
    assert refused(engine, "CREATE TABLE sneaky (id int)")
    assert refused(engine, "INSERT INTO alembic_version VALUES ('x')")
    assert refused(engine, "CREATE ROLE intruder LOGIN")


def test_running_it_again_is_harmless(database: str) -> None:
    migrate.upgrade(database, runtime_password="a-test-password-for-the-runtime-login")
    with runtime_engine(database).begin() as c:
        assert c.execute(text("SELECT 1")).scalar_one() == 1

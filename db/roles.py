"""A database login for the running app that cannot rewrite history.

Migrations run as the database owner. The API and worker should run as `retriv_app`: it can read and write the
application's tables but only read and insert in `audit_log`, owns nothing (so it cannot drop the audit triggers or
change who may do what), and is not a superuser. A compromised API or worker then cannot erase its own tracks.

`ensure_runtime_role` is idempotent; `python -m db.migrate` calls it after the migrations when RUNTIME_DB_PASSWORD is
set. The owner's credentials belong only to the one-off migrate container, never to the API or worker.
"""

from sqlalchemy import Connection, text

RUNTIME_ROLE = "retriv_app"

_SQL = """
DO $$
DECLARE pw text := current_setting('retriv.runtime_password');
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'retriv_app') THEN
        EXECUTE 'CREATE ROLE retriv_app LOGIN';
    END IF;
    EXECUTE format('ALTER ROLE retriv_app WITH LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE', pw);
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO retriv_app', current_database());
    GRANT USAGE ON SCHEMA public TO retriv_app;
    GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO retriv_app;
    GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO retriv_app;
    -- the audit trail is append-only for the app; the schema version is the migrations' business
    REVOKE UPDATE, DELETE, TRUNCATE ON audit_log FROM retriv_app;
    REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON alembic_version FROM retriv_app;
    -- tables added by later migrations are usable at once
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO retriv_app;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO retriv_app;
END
$$
"""


def ensure_runtime_role(connection: Connection, password: str) -> None:
    """Create or refresh the runtime role. Must run as the database owner (or a superuser)."""
    if not password:
        raise ValueError("RUNTIME_DB_PASSWORD is empty")
    # The password goes in as a bound setting, never spliced into SQL.
    connection.execute(text("SELECT set_config('retriv.runtime_password', :pw, true)"), {"pw": password})
    connection.execute(text(_SQL))

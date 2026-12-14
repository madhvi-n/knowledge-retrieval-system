"""Apply the database migrations, safely when several replicas start at the same moment.

    python -m db.migrate

A Postgres advisory lock makes the replicas take turns; the ones that wait find nothing left to do. Run it as the
database owner, before the API and worker start (docker-compose runs it as a one-off `migrate` service). When
RUNTIME_DB_PASSWORD is set it also creates or refreshes the limited login the API and worker use (db/roles.py).
"""

import logging
import sys

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from api.config import get_settings
from db.roles import ensure_runtime_role

LOCK_ID = 727_274_001  # any number the app alone uses
log = logging.getLogger("retriv.migrate")


def upgrade(database_url: str | None = None, runtime_password: str | None = None) -> None:
    settings = get_settings()
    url = database_url or settings.database_url
    runtime_password = settings.runtime_db_password if runtime_password is None else runtime_password
    engine = create_engine(url)
    try:
        with engine.connect() as lock_connection:
            lock_connection.execute(text("SELECT pg_advisory_lock(:id)"), {"id": LOCK_ID})
            try:
                config = Config("alembic.ini")
                config.attributes["url"] = url
                command.upgrade(config, "head")
            finally:
                lock_connection.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": LOCK_ID})
        if runtime_password:
            with engine.begin() as connection:
                ensure_runtime_role(connection, runtime_password)
    finally:
        engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    try:
        upgrade()
    except Exception as e:  # noqa: BLE001 - say what failed without printing connection details
        log.error("migration_failed error=%s", type(e).__name__)
        sys.exit(1)
    log.info("migrations_applied")

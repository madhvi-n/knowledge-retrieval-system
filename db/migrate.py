"""Apply the database migrations, safely when several replicas start at the same moment.

    python -m db.migrate

A Postgres advisory lock makes the replicas take turns; the ones that wait find nothing left to do. The API
runs this before it starts serving (docker-compose and the Container Apps both use it).
"""

import logging
import sys

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from api.config import get_settings

LOCK_ID = 727_274_001  # any number the app alone uses
log = logging.getLogger("retriv.migrate")


def upgrade(database_url: str | None = None) -> None:
    url = database_url or get_settings().database_url
    engine = create_engine(url)
    try:
        with engine.connect() as lock_connection:
            lock_connection.execute(text("SELECT pg_advisory_lock(:id)"), {"id": LOCK_ID})
            try:
                command.upgrade(Config("alembic.ini"), "head")
            finally:
                lock_connection.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": LOCK_ID})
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

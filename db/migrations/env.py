from alembic import context
from sqlalchemy import create_engine

from api.config import get_settings
from db.models import Base

target_metadata = Base.metadata


def run_migrations_online() -> None:
    # db.migrate passes the URL it was given; the alembic command line falls back to the settings.
    engine = create_engine(context.config.attributes.get("url") or get_settings().database_url)
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()

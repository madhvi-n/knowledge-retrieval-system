"""Rebuild the search index from the database and the stored files.

    python -m api.reindex                      # queue every document for processing again
    python -m api.reindex --as admin@example.com

The index is derived data: Postgres holds the documents and versions, the file store holds the originals. If the
search index is lost or damaged, this queues a fresh version of every current document; each keeps answering from
its old passages until the new ones are ready (see the runbook). Already queued or running documents are left alone.
"""

import argparse
import sys
import uuid
from types import SimpleNamespace
from typing import Any, cast

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.audit import audit
from api.routes.documents import IN_FLIGHT, newest_version, start_reindex
from db.models import Document, User


def reindex_all(app: Any, db: Session, user_id: uuid.UUID | None) -> int:
    """Queue every current, idle document. Returns how many. The caller does not need to commit."""
    request = cast(Request, SimpleNamespace(app=app))  # the helpers only read app.state
    count = 0
    for doc in db.scalars(
        select(Document).where(Document.deleted_at.is_(None), Document.current_version_id.is_not(None))
    ):
        if doc.status in IN_FLIGHT:
            continue
        start_reindex(db, request, doc, newest_version(db, doc.id), cast(uuid.UUID, user_id))
        count += 1
    audit(db, "reindex_all", user_id=user_id, target_type="index", details={"documents": count, "via": "cli"})
    db.commit()
    return count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m api.reindex")
    parser.add_argument("--as", dest="email", help="the admin the new versions are recorded under (default: the first)")
    args = parser.parse_args(argv)

    from api.main import create_app

    app = create_app()
    with app.state.sessionmaker() as db:
        query = select(User).where(User.role == "admin", User.disabled.is_(False))
        if args.email:
            query = query.where(User.email == args.email.lower())
        admin = db.scalars(query.order_by(User.created_at)).first()
        if admin is None:
            print("No matching admin account found.", file=sys.stderr)
            return 1
        count = reindex_all(app, db, admin.id)
    print(f"Queued {count} documents. Watch the Documents page, or the worker's logs, for progress.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

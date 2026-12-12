"""Local testing helper: an admin, a collection and some documents in one command.

    python -m api.dev_seed --email you@example.com --name "Your Name" --collection Handbook docs/*.pdf

The password is typed at a prompt, as with create-admin; there is no default account. Safe to run
again: an existing admin or collection is reused, and a file already in the collection is skipped.
Refuses to run when APP_ENV=production. The worker (python -m worker.main) then indexes the files.
"""

import argparse
import getpass
import hashlib
import sys
import uuid
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from api.audit import audit
from api.config import Settings, get_settings
from api.security import make_hasher
from api.users import CreateAdminError, create_admin
from core.files import FileStore, LocalFileStore
from core.parsing.detect import clean_filename, detect
from core.parsing.errors import UnsupportedFile
from db.models import Collection, Document, DocumentVersion, User
from db.queue import JobQueue, PostgresJobQueue


def ensure_collection(db: Session, name: str, admin: User) -> Collection:
    found = db.scalars(select(Collection).where(Collection.name == name)).first()
    if found:
        return found
    collection = Collection(name=name, created_by=admin.id)
    db.add(collection)
    db.flush()
    audit(
        db,
        "collection_created",
        user_id=admin.id,
        target_type="collection",
        target_id=collection.id,
        details={"via": "dev_seed"},
    )
    return collection


def add_file(
    db: Session, store: FileStore, queue: JobQueue, collection: Collection, admin: User, path: Path, max_mb: int
) -> str:
    """Queue one file the way the upload route does. Returns a one-line result."""
    data = path.read_bytes()
    if len(data) > max_mb * 1024 * 1024:
        return f"skipped {path.name}: larger than {max_mb} MB"
    try:
        kind = detect(data, path.name)
    except UnsupportedFile as e:
        return f"skipped {path.name}: {e.message}"
    sha = hashlib.sha256(data).hexdigest()
    name = clean_filename(path.name)
    same = db.scalars(
        select(Document.id)
        .join(DocumentVersion, DocumentVersion.document_id == Document.id)
        .where(Document.collection_id == collection.id, Document.deleted_at.is_(None), DocumentVersion.sha256 == sha)
    ).first()
    if (
        same
        or db.scalars(
            select(Document.id).where(
                Document.collection_id == collection.id, Document.name == name, Document.deleted_at.is_(None)
            )
        ).first()
    ):
        return f"skipped {path.name}: already in the collection"
    document = Document(collection_id=collection.id, name=name, status="queued", created_by=admin.id)
    db.add(document)
    db.flush()
    version_id = uuid.uuid4()
    key = f"documents/{document.id}/{version_id}"
    store.put(key, data)
    db.add(
        DocumentVersion(
            id=version_id,
            document_id=document.id,
            file_key=key,
            sha256=sha,
            size_bytes=len(data),
            mime_type=kind.mime,
            uploaded_by=admin.id,
        )
    )
    db.flush()
    queue.enqueue(db, version_id)
    audit(
        db,
        "document_uploaded",
        user_id=admin.id,
        target_type="document",
        target_id=document.id,
        details={"name": name, "via": "dev_seed"},
    )
    return f"queued {name}"


def run(settings: Settings, *, email: str, name: str, password: str, collection: str, files: list[Path]) -> list[str]:
    if settings.is_production:
        raise SystemExit("dev_seed refuses to run when APP_ENV=production.")
    sessions = sessionmaker(create_engine(settings.database_url), expire_on_commit=False)
    out: list[str] = []
    with sessions() as db:
        admin = db.scalars(select(User).where(User.email == email.strip().lower())).first()
        if admin is None:
            admin = create_admin(db, make_hasher(settings), email=email, name=name, password=password)
            out.append(f"created admin {admin.email}")
        else:
            out.append(f"admin {admin.email} already exists (password unchanged)")
        coll = ensure_collection(db, collection, admin)
        db.commit()
        out.append(f"collection “{coll.name}” is ready")
        store, queue = LocalFileStore(settings.file_store_dir), PostgresJobQueue(sessions)
        for path in files:
            out.append(add_file(db, store, queue, coll, admin, path, settings.max_upload_mb))
            db.commit()
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m api.dev_seed")
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--collection", default="Handbook")
    parser.add_argument(
        "--password-stdin", action="store_true", help="read the password from standard input (for scripts)"
    )
    parser.add_argument("files", nargs="*", type=Path, help="documents to add to the collection")
    args = parser.parse_args(argv)
    missing = [str(f) for f in args.files if not f.is_file()]
    if missing:
        print("Not found: " + ", ".join(missing), file=sys.stderr)
        return 1
    if args.password_stdin:
        password = sys.stdin.readline().rstrip("\n")
    else:
        password = getpass.getpass("Password (used only if the admin doesn't exist yet): ")
    try:
        for line in run(
            get_settings(),
            email=args.email,
            name=args.name,
            password=password,
            collection=args.collection,
            files=args.files,
        ):
            print(line)
    except CreateAdminError as e:
        print(e, file=sys.stderr)
        return 1
    print("Next: run the worker (python -m worker.main) so the queued files get indexed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

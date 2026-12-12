"""Documents: list, upload, replace, re-index, remove, and the ingestion jobs behind them."""

import hashlib
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from api import guards, permissions
from api.audit import audit
from api.deps import Db, Editor, Reader, client_ip, now_utc
from core.files import FileNotInStore, FileStore
from core.parsing.detect import Detected, clean_filename, detect
from core.parsing.errors import UnsupportedFile
from core.passages import overlap_length, running_header_length
from db.models import Chunk, Document, DocumentVersion, IngestionJob, User

router = APIRouter()

IN_FLIGHT = ("queued", "processing")
BUSY = "This document is still being processed. Try again when it finishes."


class UploadResult(BaseModel):
    name: str
    status: Literal["queued", "skipped", "rejected"]
    document_id: uuid.UUID | None = None
    reason: str | None = None


def _file_key(document_id: uuid.UUID, version_id: uuid.UUID) -> str:
    return f"documents/{document_id}/{version_id}"  # generated here, never taken from a user


def _read_upload(upload: UploadFile, limit_mb: int) -> tuple[str, bytes, Detected]:
    """The cleaned name, the bytes and the detected type. Raises UnsupportedFile with the reason."""
    name = clean_filename(upload.filename or "")
    data = upload.file.read(limit_mb * 1024 * 1024 + 1)
    if len(data) > limit_mb * 1024 * 1024:
        raise UnsupportedFile(f"This file is larger than {limit_mb} MB.")
    return name, data, detect(data, name)


def _new_version(
    db: Session, request: Request, document: Document, *, data: bytes, kind: Detected, sha: str, user_id: uuid.UUID
) -> DocumentVersion:
    """Store the file, add a version and queue it. The caller commits."""
    store: FileStore = request.app.state.file_store
    version_id = uuid.uuid4()
    key = _file_key(document.id, version_id)
    store.put(key, data)
    version = DocumentVersion(
        id=version_id,
        document_id=document.id,
        file_key=key,
        sha256=sha,
        size_bytes=len(data),
        mime_type=kind.mime,
        uploaded_by=user_id,
    )
    db.add(version)
    db.flush()
    request.app.state.queue.enqueue(db, version.id)
    document.status = "queued"
    document.error = None
    return version


def start_reindex(
    db: Session, request: Request, document: Document, latest: DocumentVersion, user_id: uuid.UUID
) -> DocumentVersion:
    """Queue processing of `latest` (the newest version). The caller commits.

    A failed version is tried again as it is. A version that is already current becomes a new version of
    the same file, because its passages keep answering questions until the new ones are ready.
    """
    if latest.id != document.current_version_id:
        request.app.state.queue.enqueue(db, latest.id)
        document.status, document.error = "queued", None
        return latest
    data = request.app.state.file_store.get(latest.file_key)
    return _new_version(
        db,
        request,
        document,
        data=data,
        kind=Detected(latest.mime_type, latest.mime_type),
        sha=latest.sha256,
        user_id=user_id,
    )


def newest_version(db: Session, document_id: uuid.UUID) -> DocumentVersion:
    return db.scalars(
        select(DocumentVersion)
        .where(DocumentVersion.document_id == document_id)
        .order_by(DocumentVersion.uploaded_at.desc())
        .limit(1)
    ).one()


@router.get("/collections/{collection_id}/documents")
def list_documents(collection_id: uuid.UUID, auth: Reader, db: Db) -> list[dict[str, object]]:
    permissions.get_collection(db, auth.user, collection_id)
    newest = (
        select(DocumentVersion.document_id, func.max(DocumentVersion.uploaded_at).label("at"))
        .group_by(DocumentVersion.document_id)
        .subquery()
    )
    rows = db.execute(
        select(Document, DocumentVersion, User.name, newest.c.at)
        .outerjoin(DocumentVersion, DocumentVersion.id == Document.current_version_id)
        .outerjoin(newest, newest.c.document_id == Document.id)
        .outerjoin(User, User.id == func.coalesce(DocumentVersion.uploaded_by, Document.created_by))
        .where(Document.collection_id == collection_id, Document.deleted_at.is_(None))
        .order_by(Document.name)
    )
    return [
        {
            "id": d.id,
            "name": d.name,
            "status": d.status,
            "error": d.error,
            "pages": v.pages if v else None,
            "chunks": v.chunks if v else None,
            "mime_type": v.mime_type if v else None,
            "size_bytes": v.size_bytes if v else None,
            "updated_by": who,
            "updated_at": at or d.created_at,
            "created_at": d.created_at,
        }
        for d, v, who, at in rows
    ]


@router.post("/collections/{collection_id}/documents")
def upload_documents(
    collection_id: uuid.UUID,
    files: Annotated[list[UploadFile], File()],
    auth: Editor,
    db: Db,
    request: Request,
) -> list[UploadResult]:
    guards.limit(request, "changes", str(auth.user.id), request.app.state.settings.changes_per_minute, 60)
    permissions.get_collection(db, auth.user, collection_id, edit=True)
    settings = request.app.state.settings
    if len(files) > settings.max_files_per_upload:
        raise HTTPException(422, f"You can upload up to {settings.max_files_per_upload} files at a time.")
    results: list[UploadResult] = []
    for upload in files:
        name = clean_filename(upload.filename or "")
        try:
            name, data, kind = _read_upload(upload, settings.max_upload_mb)
        except UnsupportedFile as e:
            results.append(UploadResult(name=name, status="rejected", reason=e.message))
            continue
        sha = hashlib.sha256(data).hexdigest()
        # "Already in use" means the current version, or the only version so far if it is still being processed.
        same_file = db.scalars(
            select(Document)
            .join(DocumentVersion, DocumentVersion.document_id == Document.id)
            .where(
                Document.collection_id == collection_id,
                Document.deleted_at.is_(None),
                Document.status != "failed",
                DocumentVersion.sha256 == sha,
                or_(DocumentVersion.id == Document.current_version_id, Document.current_version_id.is_(None)),
            )
        ).first()
        if same_file is not None:
            results.append(
                UploadResult(
                    name=name,
                    status="skipped",
                    document_id=same_file.id,
                    reason=f"This file is already in the collection as “{same_file.name}”.",
                )
            )
            continue
        same_name = db.scalars(
            select(Document.id).where(
                Document.collection_id == collection_id, Document.deleted_at.is_(None), Document.name == name
            )
        ).first()
        if same_name is not None:
            results.append(
                UploadResult(
                    name=name,
                    status="rejected",
                    document_id=same_name,
                    reason="A document with this name is already here. Use Replace to upload a new version.",
                )
            )
            continue
        document = Document(collection_id=collection_id, name=name, status="queued", created_by=auth.user.id)
        db.add(document)
        db.flush()
        try:
            version = _new_version(db, request, document, data=data, kind=kind, sha=sha, user_id=auth.user.id)
        except OSError:
            db.rollback()
            results.append(UploadResult(name=name, status="rejected", reason="This file couldn't be saved. Try again."))
            continue
        audit(
            db,
            "document_uploaded",
            user_id=auth.user.id,
            target_type="document",
            target_id=document.id,
            ip=client_ip(request),
            details={"name": name, "version_id": str(version.id), "size_bytes": len(data), "type": kind.kind},
        )
        db.commit()
        results.append(UploadResult(name=name, status="queued", document_id=document.id))
    return results


def _passages(request: Request, db: Session, version: DocumentVersion | None) -> list[dict[str, object]]:
    """The current version's passages in reading order, with the parts that repeat marked."""
    if version is None:
        return []
    rows = list(db.scalars(select(Chunk).where(Chunk.document_version_id == version.id).order_by(Chunk.ordinal)))
    backend, _ = request.app.state.index.current()
    with request.app.state.index.lock:
        texts = backend.get_chunks([str(r.id) for r in rows])
    first_on_page: dict[int | None, str] = {}
    for r in rows:
        if r.page not in first_on_page and str(r.id) in texts:
            first_on_page[r.page] = texts[str(r.id)].text
    header = running_header_length(list(first_on_page.values())) if len(first_on_page) > 1 else 0
    out: list[dict[str, object]] = []
    previous = ""
    for r in rows:
        chunk = texts.get(str(r.id))
        text = chunk.text if chunk else None
        muted: list[list[int]] = []
        if text is not None:
            overlap = overlap_length(previous, text)
            if overlap:
                muted.append([0, overlap])
            elif header and r.page is not None and first_on_page.get(r.page) == text:
                muted.append([0, header])
            previous = text
        out.append(
            {
                "id": r.id,
                "ordinal": r.ordinal,
                "page": r.page,
                "heading_path": r.heading_path,
                "token_count": r.token_count,
                "text": text,
                "muted": muted,
            }
        )
    return out


@router.get("/documents/{document_id}")
def get_document(document_id: uuid.UUID, auth: Reader, db: Db, request: Request) -> dict[str, object]:
    doc = permissions.get_document(db, auth.user, document_id)
    rows = db.execute(
        select(DocumentVersion, User.name)
        .outerjoin(User, User.id == DocumentVersion.uploaded_by)
        .where(DocumentVersion.document_id == doc.id)
        .order_by(DocumentVersion.uploaded_at.desc())
    ).all()
    current = next((v for v, _ in rows if v.id == doc.current_version_id), None)
    editable = permissions.editable_collections(db, auth.user)
    return {
        "id": doc.id,
        "collection_id": doc.collection_id,
        "name": doc.name,
        "status": doc.status,
        "error": doc.error,
        "current_version_id": doc.current_version_id,
        "pages": current.pages if current else None,
        "can_edit": doc.collection_id in editable,
        "passages": _passages(request, db, current),
        "versions": [
            {
                "id": v.id,
                "size_bytes": v.size_bytes,
                "mime_type": v.mime_type,
                "pages": v.pages,
                "chunks": v.chunks,
                "uploaded_by": v.uploaded_by,
                "uploaded_by_name": who,
                "uploaded_at": v.uploaded_at,
                "replaced_at": v.replaced_at,
            }
            for v, who in rows
        ],
    }


def _document_to_change(db: Session, auth_user: User, document_id: uuid.UUID) -> Document:
    """The document, locked for this request. 404 unless the user can edit its collection."""
    permissions.get_document(db, auth_user, document_id, edit=True)
    return db.scalars(
        select(Document).where(Document.id == document_id).with_for_update().execution_options(populate_existing=True)
    ).one()


@router.put("/documents/{document_id}")
def replace_document(
    document_id: uuid.UUID, file: Annotated[UploadFile, File()], auth: Editor, db: Db, request: Request
) -> UploadResult:
    guards.limit(request, "changes", str(auth.user.id), request.app.state.settings.changes_per_minute, 60)
    document = _document_to_change(db, auth.user, document_id)
    if document.status in IN_FLIGHT:
        raise HTTPException(409, BUSY)
    try:
        _, data, kind = _read_upload(file, request.app.state.settings.max_upload_mb)
    except UnsupportedFile as e:
        raise HTTPException(422, e.message) from None
    sha = hashlib.sha256(data).hexdigest()
    current = db.get(DocumentVersion, document.current_version_id) if document.current_version_id else None
    if current is not None and current.sha256 == sha:
        return UploadResult(
            name=document.name,
            status="skipped",
            document_id=document.id,
            reason="This is the same file that is already in use, so nothing changed.",
        )
    try:
        version = _new_version(db, request, document, data=data, kind=kind, sha=sha, user_id=auth.user.id)
    except OSError:
        db.rollback()
        raise HTTPException(500, "This file couldn't be saved. Try again.") from None
    audit(
        db,
        "document_replaced",
        user_id=auth.user.id,
        target_type="document",
        target_id=document.id,
        ip=client_ip(request),
        details={"version_id": str(version.id), "size_bytes": len(data), "type": kind.kind},
    )
    db.commit()
    return UploadResult(name=document.name, status="queued", document_id=document.id)


@router.post("/documents/{document_id}/reindex")
def reindex_document(document_id: uuid.UUID, auth: Editor, db: Db, request: Request) -> UploadResult:
    """Process the newest version again: retries one that failed, or rebuilds the passages of the current one."""
    document = _document_to_change(db, auth.user, document_id)
    if document.status in IN_FLIGHT:
        raise HTTPException(409, BUSY)
    latest = start_reindex(db, request, document, newest_version(db, document.id), auth.user.id)
    audit(
        db,
        "document_reindexed",
        user_id=auth.user.id,
        target_type="document",
        target_id=document.id,
        ip=client_ip(request),
        details={"version_id": str(latest.id)},
    )
    db.commit()
    return UploadResult(name=document.name, status="queued", document_id=document.id)


@router.post("/documents/{document_id}/versions/{version_id}/restore")
def restore_version(
    document_id: uuid.UUID, version_id: uuid.UUID, auth: Editor, db: Db, request: Request
) -> UploadResult:
    """Make an earlier version the live one again, as a new version of the same file."""
    document = _document_to_change(db, auth.user, document_id)
    if document.status in IN_FLIGHT:
        raise HTTPException(409, BUSY)
    old = db.get(DocumentVersion, version_id)
    if old is None or old.document_id != document.id:
        raise permissions.NotVisible
    if old.id == document.current_version_id:
        raise HTTPException(409, "This version is already the one in use.")
    try:
        data = request.app.state.file_store.get(old.file_key)
    except FileNotInStore:
        raise HTTPException(410, "The file for this version is no longer stored.") from None
    version = _new_version(
        db,
        request,
        document,
        data=data,
        kind=Detected(old.mime_type, old.mime_type),
        sha=old.sha256,
        user_id=auth.user.id,
    )
    audit(
        db,
        "document_version_restored",
        user_id=auth.user.id,
        target_type="document",
        target_id=document.id,
        ip=client_ip(request),
        details={"restored_version_id": str(old.id), "version_id": str(version.id)},
    )
    db.commit()
    return UploadResult(name=document.name, status="queued", document_id=document.id)


@router.delete("/documents/{document_id}", status_code=204)
def remove_document(document_id: uuid.UUID, auth: Editor, db: Db, request: Request) -> None:
    document = _document_to_change(db, auth.user, document_id)
    document.deleted_at = now_utc(request)
    audit(
        db,
        "document_removed",
        user_id=auth.user.id,
        target_type="document",
        target_id=document.id,
        ip=client_ip(request),
        details={"name": document.name},
    )
    db.commit()


class JobOut(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    document_name: str
    state: str
    stage: str | None
    progress: int
    attempts: int
    error: str | None


@router.get("/jobs")
def list_jobs(collection_id: uuid.UUID, auth: Editor, db: Db) -> list[JobOut]:
    """The latest job of every document in a collection the user can edit."""
    permissions.get_collection(db, auth.user, collection_id, edit=True)
    rows = db.execute(
        select(IngestionJob, Document)
        .join(DocumentVersion, DocumentVersion.id == IngestionJob.document_version_id)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(Document.collection_id == collection_id, Document.deleted_at.is_(None))
        .order_by(IngestionJob.created_at.desc())
    )
    latest: dict[uuid.UUID, JobOut] = {}
    for job, document in rows:
        latest.setdefault(
            document.id,
            JobOut(
                id=job.id,
                document_id=document.id,
                document_name=document.name,
                state=job.state,
                stage=job.stage,
                progress=job.progress,
                attempts=job.attempts,
                error=job.error,
            ),
        )
    return list(latest.values())

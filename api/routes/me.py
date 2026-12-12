from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select

from api import permissions
from api.deps import Auth, Db, Reader, current_user_any_state
from api.schemas import UserOut
from api.settings_store import answer_model_for
from db.models import Chunk, Collection, Document, DocumentVersion, IngestionJob

router = APIRouter()


@router.get("/me")
def me(auth: Annotated[Auth, Depends(current_user_any_state)], db: Db) -> dict[str, object]:
    readable = permissions.readable_collections(db, auth.user)
    editable = permissions.editable_collections(db, auth.user)
    rows = db.execute(
        select(Collection.id, Collection.name).where(Collection.id.in_(readable)).order_by(Collection.name)
    )
    return {
        "user": UserOut.model_validate(auth.user, from_attributes=True),
        "csrf_token": auth.csrf,
        "readable_collections": [{"id": i, "name": n} for i, n in rows],
        "editable_collection_ids": sorted(editable, key=str),
    }


@router.get("/status")
def status(auth: Reader, db: Db, request: Request) -> dict[str, object]:
    """Counts cover only the collections the user can read."""
    readable = permissions.readable_collections(db, auth.user)
    documents = (
        db.scalar(
            select(func.count())
            .select_from(Document)
            .where(Document.collection_id.in_(readable), Document.status == "ready", Document.deleted_at.is_(None))
        )
        or 0
    )
    passages = (
        db.scalar(
            select(func.count())
            .select_from(Chunk)
            .join(DocumentVersion, DocumentVersion.id == Chunk.document_version_id)
            .join(Document, Document.current_version_id == DocumentVersion.id)
            .where(Document.collection_id.in_(readable), Document.deleted_at.is_(None))
        )
        or 0
    )
    running = (
        db.scalar(
            select(func.count())
            .select_from(IngestionJob)
            .join(DocumentVersion, DocumentVersion.id == IngestionJob.document_version_id)
            .join(Document, Document.id == DocumentVersion.document_id)
            .where(
                Document.collection_id.in_(readable),
                Document.deleted_at.is_(None),
                IngestionJob.state.in_(("queued", "processing")),
            )
        )
        or 0
    )
    cfg = request.app.state.settings
    stored = request.app.state.settings_store.retrieval
    return {
        "state": "empty" if documents == 0 else ("indexing" if running else "ready"),
        "documents": documents,
        "passages": passages,
        "running_jobs": running,
        "embedding_model": stored.embedding_model,
        "answer_model": answer_model_for(cfg.answerer_name, stored.answer_model),
        "embedding_provider": cfg.embedder_name,
        "answer_provider": cfg.answerer_name,
    }

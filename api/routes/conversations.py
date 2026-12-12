"""Conversations, their sources, feedback on answers, and starter questions."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from api import permissions
from api.deps import Db, Reader
from db.models import Chunk, Conversation, Document, DocumentVersion, Feedback, Message, MessageSource

router = APIRouter()

REASONS = Literal["wrong", "incomplete", "wrong_source", "outdated", "other"]


class ConversationOut(BaseModel):
    id: uuid.UUID
    title: str
    updated_at: datetime


class ConversationIn(BaseModel):
    title: str = Field(default="New chat", min_length=1, max_length=300)


class FeedbackIn(BaseModel):
    rating: Literal["up", "down"]
    reason: REASONS | None = None
    comment: str | None = Field(default=None, max_length=2000)


def _own(db: Db, auth_user_id: uuid.UUID, conversation_id: uuid.UUID) -> Conversation:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None or conversation.user_id != auth_user_id:
        raise permissions.NotVisible  # even an admin cannot see someone else's conversation
    return conversation


def _out(c: Conversation) -> ConversationOut:
    return ConversationOut(id=c.id, title=c.title, updated_at=c.updated_at)


@router.get("/conversations")
def list_conversations(
    auth: Reader, db: Db, q: Annotated[str | None, Query(max_length=200)] = None
) -> list[ConversationOut]:
    stmt = select(Conversation).where(Conversation.user_id == auth.user.id)
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        stmt = stmt.where(Conversation.title.ilike(f"%{escaped}%", escape="\\"))
    return [_out(c) for c in db.scalars(stmt.order_by(Conversation.updated_at.desc()).limit(200))]


@router.post("/conversations", status_code=201)
def start_conversation(body: ConversationIn, auth: Reader, db: Db, request: Request) -> ConversationOut:
    conversation = Conversation(user_id=auth.user.id, title=body.title, updated_at=request.app.state.clock())
    db.add(conversation)
    db.commit()
    return _out(conversation)


@router.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: uuid.UUID, auth: Reader, db: Db, request: Request) -> dict[str, object]:
    conversation = _own(db, auth.user.id, conversation_id)
    messages = list(
        db.scalars(
            select(Message).where(Message.conversation_id == conversation.id).order_by(Message.created_at, Message.id)
        )
    )
    ids = [m.id for m in messages]
    sources = list(db.scalars(select(MessageSource).where(MessageSource.message_id.in_(ids)).order_by(MessageSource.n)))
    ratings = dict(
        db.execute(
            select(Feedback.message_id, Feedback.rating).where(
                Feedback.user_id == auth.user.id, Feedback.message_id.in_(ids)
            )
        ).all()
    )
    # Passage text is shown only if the user can still read its collection and the document is live.
    state = request.app.state
    backend, _ = state.index.current()
    with state.index.lock:
        chunks = backend.get_chunks([str(s.chunk_id) for s in sources if s.chunk_id])
    readable = {str(c) for c in permissions.readable_collections(db, auth.user)}
    live = {
        str(i)
        for i in db.scalars(
            select(Document.id).where(
                Document.id.in_([uuid.UUID(c.document_id) for c in chunks.values()]), Document.deleted_at.is_(None)
            )
        )
    }
    by_message: dict[uuid.UUID, list[dict[str, object]]] = {}
    for s in sources:
        chunk = chunks.get(str(s.chunk_id))
        shown = chunk is not None and chunk.collection_id in readable and chunk.document_id in live
        by_message.setdefault(s.message_id, []).append(
            {
                "n": s.n,
                "chunk_id": str(s.chunk_id) if shown else None,
                "cited": s.cited,
                "available": shown,
                "document": chunk.document_name if shown and chunk else None,
                "document_id": chunk.document_id if shown and chunk else None,
                "page": chunk.page if shown and chunk else None,
                "text": chunk.text if shown and chunk else None,
                "highlight": s.highlight if shown else None,
                "dense_rank": s.dense_rank,
                "sparse_rank": s.sparse_rank,
                "fused_rank": s.fused_rank,
                "final_rank": s.final_rank,
                "scores": s.scores,
            }
        )
    return {
        **_out(conversation).model_dump(),
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "text": m.text,
                "model": m.model,
                "provider": m.provider,
                "cached": m.cached,
                "abstained": m.abstained,
                "latency_ms": m.latency_ms,
                "ttft_ms": m.ttft_ms,
                "created_at": m.created_at,
                "feedback": ratings.get(m.id),
                "sources": by_message.get(m.id, []),
            }
            for m in messages
        ],
    }


@router.patch("/conversations/{conversation_id}")
def rename_conversation(conversation_id: uuid.UUID, body: ConversationIn, auth: Reader, db: Db) -> ConversationOut:
    conversation = _own(db, auth.user.id, conversation_id)
    conversation.title = body.title
    db.commit()
    return _out(conversation)


@router.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: uuid.UUID, auth: Reader, db: Db) -> None:
    db.delete(_own(db, auth.user.id, conversation_id))
    db.commit()


@router.post("/messages/{message_id}/feedback", status_code=204)
def give_feedback(message_id: uuid.UUID, body: FeedbackIn, auth: Reader, db: Db) -> None:
    message = db.get(Message, message_id)
    if message is None or message.role != "assistant":
        raise permissions.NotVisible
    _own(db, auth.user.id, message.conversation_id)
    existing = db.scalars(
        select(Feedback).where(Feedback.message_id == message.id, Feedback.user_id == auth.user.id)
    ).first()
    if existing is None:
        existing = Feedback(message_id=message.id, user_id=auth.user.id, rating=body.rating)
        db.add(existing)
    existing.rating, existing.comment = body.rating, body.comment
    existing.reason = body.reason if body.rating == "down" else None
    db.commit()


@router.get("/suggestions")
def suggestions(auth: Reader, db: Db) -> list[str]:
    """Up to three starter questions, from the section headings of documents the user can read."""
    readable = permissions.readable_collections(db, auth.user)
    headings = db.scalars(
        select(Chunk.heading_path)
        .join(DocumentVersion, DocumentVersion.id == Chunk.document_version_id)
        .join(Document, Document.current_version_id == DocumentVersion.id)
        .where(Document.collection_id.in_(readable), Document.deleted_at.is_(None), Chunk.heading_path.is_not(None))
        .group_by(Chunk.heading_path)
        .order_by(func.length(Chunk.heading_path), Chunk.heading_path)
        .limit(3)
    )
    return [f"What does the section “{h.split(' > ')[-1]}” say?" for h in headings if h]

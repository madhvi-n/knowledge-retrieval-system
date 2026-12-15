"""POST /ask: stream an answer as JSON lines (see api/streaming.py for the events)."""

import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from api import budget, guards, permissions
from api.deps import Db, Reader
from api.streaming import AskRun, ask_events
from core import telemetry
from db.models import Collection, Conversation, Message
from rag.answer import Turn

router = APIRouter()


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    conversation_id: uuid.UUID | None = None
    collection_ids: list[uuid.UUID] | None = None  # a subset of what the user can read
    rerank: bool | None = None
    regenerate: bool = False  # replace the last answer of the conversation with a new one


@router.post("/ask")
def ask(body: AskIn, auth: Reader, db: Db, request: Request) -> StreamingResponse:
    question = body.question.strip()
    if not question:
        raise HTTPException(422, "Type a question first.")
    cfg = request.app.state.settings
    guards.limit(request, "ask-minute", str(auth.user.id), cfg.questions_per_minute, 60)
    guards.limit(request, "ask-day", str(auth.user.id), cfg.questions_per_day, 86400)
    with telemetry.span("permissions") as permission_span:
        readable = permissions.readable_collections(db, auth.user)
        permission_span.set_attribute("readable_collections", len(readable))
    chosen = set(body.collection_ids) if body.collection_ids is not None else readable
    if not chosen <= readable:
        raise permissions.NotVisible  # a collection you cannot read looks like one that does not exist
    now = request.app.state.clock()
    if cfg.daily_spend_limit_usd > 0 and budget.spent_today(db, now) >= cfg.daily_spend_limit_usd:
        raise HTTPException(
            429,
            detail={
                "code": "daily_limit_reached",
                "message": "Today's overall allowance for questions has been used up. Try again tomorrow, "
                "or ask an admin to raise it.",
            },
        )
    over = budget.exhausted(db, list(chosen), now)
    if over:
        raise HTTPException(
            429,
            detail={
                "code": "budget_reached",
                "message": f"This month's budget for {', '.join(over)} has been used up. "
                "An admin can raise it, or you can ask about other collections.",
            },
        )
    names = dict(db.execute(select(Collection.id, Collection.name).where(Collection.id.in_(chosen))).all())
    allowed = {str(i): n for i, n in names.items()}

    if body.conversation_id is not None:
        conversation = db.get(Conversation, body.conversation_id)
        if conversation is None or conversation.user_id != auth.user.id:
            raise permissions.NotVisible
    else:
        conversation = Conversation(user_id=auth.user.id, title=" ".join(question.split())[:60])
        db.add(conversation)
        db.flush()
    messages = list(
        db.scalars(
            select(Message).where(Message.conversation_id == conversation.id).order_by(Message.created_at, Message.id)
        )
    )
    if body.regenerate:
        while messages and messages[-1].role == "assistant":
            db.execute(delete(Message).where(Message.id == messages.pop().id))
        if messages and messages[-1].role == "user":
            db.execute(delete(Message).where(Message.id == messages.pop().id))
    history = [Turn(m.role, m.text) for m in messages]
    db.add(Message(conversation_id=conversation.id, role="user", text=question))
    conversation.updated_at = request.app.state.clock()
    db.commit()

    run = AskRun(auth.user.id, conversation.id, question, allowed, history, body.rerank)
    return StreamingResponse(
        ask_events(request.app.state, run),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )

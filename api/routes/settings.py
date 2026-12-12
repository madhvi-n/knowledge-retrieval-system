"""Admin settings: current values with their allowed ranges, a re-index estimate, saving and history."""

import math
import uuid
from typing import Any

from annotated_types import Ge, Gt, Le, Lt
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api import guards
from api.audit import audit
from api.deps import Admin, Db, client_ip
from api.routes.documents import IN_FLIGHT, newest_version, start_reindex
from api.settings_store import (
    ANSWER_MODELS,
    EMBEDDING_MODELS,
    REINDEX_FIELDS,
    SettingsError,
    changed_fields,
    current_row,
    default_retrieval,
    to_row,
    validate,
)
from core.answer import DEFAULT_SYSTEM_PROMPT
from core.settings import RetrievalSettings
from db.models import Chunk, Document, DocumentVersion, SettingsHistory, User

router = APIRouter()


class SettingsIn(BaseModel):
    settings: dict[str, Any] = Field(default_factory=dict)  # only the fields being changed
    system_prompt: str | None = None
    confirm_reindex: bool = False


class RevertIn(BaseModel):
    confirm_reindex: bool = False


def _bounds(name: str) -> dict[str, Any]:
    info = RetrievalSettings.model_fields[name]
    out: dict[str, Any] = {}
    for m in info.metadata:
        if isinstance(m, Ge | Gt):
            out["min"] = m.ge if isinstance(m, Ge) else m.gt
        if isinstance(m, Le | Lt):
            out["max"] = m.le if isinstance(m, Le) else m.lt
    args = getattr(info.annotation, "__args__", None)
    if args and info.annotation is not bool and not isinstance(args[0], type):
        out["choices"] = list(args)
    return out


def _describe() -> list[dict[str, Any]]:
    return [
        {"name": n, "default": f.default, **_bounds(n), "needs_reindex": n in REINDEX_FIELDS}
        for n, f in RetrievalSettings.model_fields.items()
    ]


def _defaults(request: Request) -> RetrievalSettings:
    cfg = request.app.state.settings
    return default_retrieval(cfg.embedder_name, cfg.answerer_name)


def _merged(db: Session, body: SettingsIn, request: Request) -> tuple[dict[str, Any], dict[str, Any]]:
    """(the current stored row, the row that saving `body` would store). Raises 422 on invalid values."""
    old = current_row(db) or to_row(_defaults(request), DEFAULT_SYSTEM_PROMPT)
    unknown = [k for k in body.settings if k not in RetrievalSettings.model_fields]
    if unknown:
        raise HTTPException(422, f"Unknown setting: {', '.join(unknown)}.")
    new = {**old, **body.settings}
    if body.system_prompt is not None:
        new["system_prompt"] = body.system_prompt
    return old, _checked(new, request)


def _checked(new: dict[str, Any], request: Request) -> dict[str, Any]:
    cfg = request.app.state.settings
    try:
        retrieval, prompt = validate(new, cfg.embedder_name, cfg.answerer_name)
    except SettingsError as e:
        raise HTTPException(422, str(e)) from None
    return to_row(retrieval, prompt)


def _estimate(db: Session, request: Request, old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """What processing every document again would take, with the assumptions behind the numbers."""
    cfg = request.app.state.settings
    changed = changed_fields(old, new)
    needs = any(f in REINDEX_FIELDS for f in changed)
    row = db.execute(
        select(
            func.count(func.distinct(Document.id)), func.count(Chunk.id), func.coalesce(func.sum(Chunk.token_count), 0)
        )
        .select_from(Document)
        .join(DocumentVersion, DocumentVersion.id == Document.current_version_id)
        .outerjoin(Chunk, Chunk.document_version_id == DocumentVersion.id)
        .where(Document.deleted_at.is_(None))
    ).one()
    docs, old_passages, old_tokens = int(row[0]), int(row[1]), int(row[2])
    step = max(1, new["chunk_size"] - new["chunk_overlap"])
    new_passages = math.ceil(old_tokens / step) if old_tokens else 0
    embed_tokens = new_passages * new["chunk_size"] if needs else 0
    return {
        "changed": changed,
        "needs_reindex": needs,
        "documents": docs,
        "passages_now": old_passages,
        "passages_after": new_passages if needs else old_passages,
        "tokens_to_embed": embed_tokens,
        "cost_usd": round(embed_tokens / 1_000_000 * cfg.embedding_usd_per_million_tokens, 6),
        "minutes": math.ceil(embed_tokens / cfg.reindex_tokens_per_minute) if embed_tokens else 0,
        "assumptions": {
            "usd_per_million_tokens": cfg.embedding_usd_per_million_tokens,
            "tokens_per_minute": cfg.reindex_tokens_per_minute,
        },
    }


def _reindex_everything(db: Session, request: Request, user_id: uuid.UUID) -> int:
    count = 0
    for doc in db.scalars(
        select(Document).where(Document.deleted_at.is_(None), Document.current_version_id.is_not(None))
    ):
        if doc.status in IN_FLIGHT:
            continue  # it will be processed with the new settings anyway
        start_reindex(db, request, doc, newest_version(db, doc.id), user_id)
        count += 1
    return count


def _save(
    db: Session, request: Request, user: User, old: dict[str, Any], new: dict[str, Any], confirm: bool
) -> dict[str, Any]:
    est = _estimate(db, request, old, new)
    if not est["changed"]:
        return {"saved": False, "estimate": est, "reindexed": 0}
    if est["needs_reindex"] and not confirm:
        raise HTTPException(
            409,
            detail={
                "code": "reindex_required",
                "message": "This change means every document is processed again. Confirm to continue.",
                "estimate": est,
            },
        )
    db.add(SettingsHistory(settings=new, changed_by=user.id))
    audit(
        db,
        "settings_changed",
        user_id=user.id,
        target_type="settings",
        ip=client_ip(request),
        details={"fields": est["changed"]},
    )
    reindexed = _reindex_everything(db, request, user.id) if est["needs_reindex"] else 0
    db.commit()
    request.app.state.settings_store.invalidate()
    return {"saved": True, "estimate": est, "reindexed": reindexed}


@router.get("/settings")
def get_settings(auth: Admin, db: Db, request: Request) -> dict[str, Any]:
    row = current_row(db) or to_row(_defaults(request), DEFAULT_SYSTEM_PROMPT)
    cfg = request.app.state.settings
    return {
        "settings": {k: v for k, v in row.items() if k != "system_prompt"},
        "system_prompt": row["system_prompt"],
        "default_system_prompt": DEFAULT_SYSTEM_PROMPT,
        "fields": _describe(),
        "answer_models": ANSWER_MODELS.get(cfg.answerer_name),
        "embedding_models": EMBEDDING_MODELS.get(cfg.embedder_name),
        "answer_provider": cfg.answerer_name,
        "embedding_provider": cfg.embedder_name,
    }


@router.post("/settings/estimate")
def estimate(body: SettingsIn, auth: Admin, db: Db, request: Request) -> dict[str, Any]:
    old, new = _merged(db, body, request)
    return _estimate(db, request, old, new)


@router.put("/settings")
def save_settings(body: SettingsIn, auth: Admin, db: Db, request: Request) -> dict[str, Any]:
    guards.limit(request, "changes", str(auth.user.id), request.app.state.settings.changes_per_minute, 60)
    old, new = _merged(db, body, request)
    return _save(db, request, auth.user, old, new, body.confirm_reindex)


def _short(v: Any) -> Any:
    return v if not isinstance(v, str) or len(v) <= 80 else v[:77] + "…"


@router.get("/settings/history")
def history(auth: Admin, db: Db, request: Request) -> list[dict[str, Any]]:
    rows = db.execute(
        select(SettingsHistory, User.name)
        .outerjoin(User, User.id == SettingsHistory.changed_by)
        .order_by(SettingsHistory.changed_at, SettingsHistory.id)
    ).all()
    previous = to_row(_defaults(request), DEFAULT_SYSTEM_PROMPT)
    out = []
    for h, who in rows:
        changes = [
            {"field": k, "from": _short(previous.get(k)), "to": _short(h.settings.get(k))}
            for k in changed_fields(previous, h.settings)
        ]
        out.append({"id": h.id, "changed_at": h.changed_at, "changed_by": who, "changes": changes})
        previous = h.settings
    out.reverse()
    return out


@router.post("/settings/history/{history_id}/revert")
def revert(history_id: uuid.UUID, body: RevertIn, auth: Admin, db: Db, request: Request) -> dict[str, Any]:
    guards.limit(request, "changes", str(auth.user.id), request.app.state.settings.changes_per_minute, 60)
    target = db.get(SettingsHistory, history_id)
    if target is None:
        raise HTTPException(404, "Not found.")
    old = current_row(db) or to_row(_defaults(request), DEFAULT_SYSTEM_PROMPT)
    return _save(db, request, auth.user, old, _checked(dict(target.settings), request), body.confirm_reindex)

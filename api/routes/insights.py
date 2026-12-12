"""Admin read-only views: usage and cost, answer quality, and the audit trail.

Reading is not audited. Nothing here is logged: answers and questions appear only in responses.
"""

import csv
import io
import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy import Date, cast, func, select
from sqlalchemy.orm import aliased

from api.deps import Admin, Db, now_utc
from db.models import (
    AuditLog,
    Chunk,
    Collection,
    Document,
    DocumentVersion,
    EvalRun,
    Feedback,
    Message,
    MessageSource,
    UsageEvent,
    User,
)

router = APIRouter(prefix="/admin")

Days = Annotated[int, Query(ge=1, le=365)]
TOP = 5
EVAL_HIDDEN = {"name", "passed", "judge", "thresholds"}


def _window(request: Request, days: int) -> tuple[date, datetime, list[date]]:
    today = now_utc(request).astimezone(UTC).date()
    first = today - timedelta(days=days - 1)
    return first, datetime.combine(first, time.min, tzinfo=UTC), [first + timedelta(days=i) for i in range(days)]


def _day(column: Any) -> Any:
    """The UTC calendar day of a timestamp column."""
    return cast(func.timezone("UTC", column), Date)


def _money(value: float) -> float:
    return round(float(value), 6)


def _half_up(value: float) -> int:
    return int(value + 0.5)


# ------------------------------------------------------------------ usage


@router.get("/usage")
def usage(_: Admin, db: Db, request: Request, days: Days = 30) -> dict[str, Any]:
    first, since, every_day = _window(request, days)
    answer = UsageEvent.kind == "answer"
    day = _day(UsageEvent.created_at)
    rows = db.execute(
        select(
            day,
            func.count().filter(answer),
            func.coalesce(func.sum(UsageEvent.input_tokens), 0),
            func.coalesce(func.sum(UsageEvent.output_tokens), 0),
            func.coalesce(func.sum(UsageEvent.cost_usd), 0.0),
        )
        .where(UsageEvent.created_at >= since)
        .group_by(day)
    ).all()
    per_day = {r[0]: r[1:] for r in rows}
    by_day = []
    for d in every_day:
        q, tin, tout, cost = per_day.get(d, (0, 0, 0, 0.0))
        by_day.append(
            {"date": d.isoformat(), "questions": q, "input_tokens": int(tin), "output_tokens": int(tout),
             "cost_usd": _money(cost)}
        )  # fmt: skip
    totals = {
        "questions": sum(r["questions"] for r in by_day),
        "input_tokens": sum(r["input_tokens"] for r in by_day),
        "output_tokens": sum(r["output_tokens"] for r in by_day),
        "cost_usd": _money(sum(float(r[4]) for r in rows)),
    }

    events = db.execute(
        select(UsageEvent.user_id, UsageEvent.collection_ids, UsageEvent.kind, UsageEvent.cost_usd).where(
            UsageEvent.created_at >= since
        )
    ).all()
    user_cost: dict[uuid.UUID, float] = defaultdict(float)
    user_questions: dict[uuid.UUID, int] = defaultdict(int)
    coll_cost: dict[str, float] = defaultdict(float)
    coll_questions: dict[str, float] = defaultdict(float)
    for user_id, collection_ids, kind, cost in events:
        if user_id is not None:
            user_cost[user_id] += cost
            user_questions[user_id] += kind == "answer"
        ids = collection_ids or []
        for cid in ids:  # an event's cost and question are split evenly across the collections it searched
            coll_cost[cid] += cost / len(ids)
            coll_questions[cid] += (kind == "answer") / len(ids)

    best_users = sorted(user_cost, key=lambda u: (-user_cost[u], -user_questions[u], str(u)))[:TOP]
    people = {u.id: u for u in db.scalars(select(User).where(User.id.in_(best_users)))} if best_users else {}
    top_users = [
        {"user_id": str(u), "name": people[u].name, "email": people[u].email, "questions": user_questions[u],
         "cost_usd": _money(user_cost[u])}
        for u in best_users
        if u in people
    ]  # fmt: skip

    best_colls = sorted(coll_cost, key=lambda c: (-coll_cost[c], c))[:TOP]
    valid = [uuid.UUID(c) for c in best_colls if _is_uuid(c)]
    names = (
        dict(db.execute(select(Collection.id, Collection.name).where(Collection.id.in_(valid))).all()) if valid else {}
    )
    top_collections = [
        {"collection_id": c, "name": _name(names, c),
         "questions": _half_up(coll_questions[c]), "cost_usd": _money(coll_cost[c])}
        for c in best_colls
    ]  # fmt: skip
    return {
        "days": days,
        "since": first.isoformat(),
        "totals": totals,
        "by_day": by_day,
        "top_users": top_users,
        "top_collections": top_collections,
    }


def _name(names: dict[uuid.UUID, str], cid: str) -> str:
    return names.get(uuid.UUID(cid), "(removed collection)") if _is_uuid(cid) else "(removed collection)"


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def _safe(cell: str) -> str:
    """Stop a spreadsheet from running a cell as a formula."""
    return "'" + cell if cell[:1] in ("=", "+", "-", "@", "\t", "\r") else cell


@router.get("/usage/export.csv")
def usage_export(_: Admin, db: Db, request: Request, days: Days = 30) -> Response:
    _first, since, _every = _window(request, days)
    day = _day(UsageEvent.created_at)
    email = func.coalesce(User.email, "")
    rows = db.execute(
        select(
            day,
            email,
            UsageEvent.kind,
            UsageEvent.provider,
            UsageEvent.model,
            func.count(),
            func.sum(UsageEvent.input_tokens),
            func.sum(UsageEvent.output_tokens),
            func.sum(UsageEvent.cost_usd),
        )
        .select_from(UsageEvent)
        .outerjoin(User, User.id == UsageEvent.user_id)
        .where(UsageEvent.created_at >= since)
        .group_by(day, email, UsageEvent.kind, UsageEvent.provider, UsageEvent.model)
        .order_by(day, email, UsageEvent.kind, UsageEvent.provider, UsageEvent.model)
    ).all()
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(
        ["date", "user_email", "kind", "provider", "model", "events", "input_tokens", "output_tokens", "cost_usd"]
    )
    for d, mail, kind, provider, model, events, tin, tout, cost in rows:
        writer.writerow(
            [d.isoformat(), _safe(mail), _safe(kind), _safe(provider), _safe(model), events, int(tin), int(tout),
             _money(cost)]
        )  # fmt: skip
    today = now_utc(request).astimezone(UTC).date().isoformat()
    return Response(
        out.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="retriv-usage-{today}.csv"'},
    )


# ---------------------------------------------------------------- quality


def _question_before(message: Any) -> Any:
    """The user's message just before the given assistant message in its conversation."""
    earlier = aliased(Message)
    return (
        select(earlier.text)
        .where(
            earlier.conversation_id == message.conversation_id,
            earlier.role == "user",
            earlier.created_at <= message.created_at,
        )
        .order_by(earlier.created_at.desc(), earlier.id.desc())
        .limit(1)
        .correlate(message)
        .scalar_subquery()
    )


@router.get("/quality")
def quality(_: Admin, db: Db, request: Request, days: Days = 30) -> dict[str, Any]:
    _first, since, every_day = _window(request, days)
    day = _day(Feedback.created_at)
    rated = {
        (d, rating): n
        for d, rating, n in db.execute(
            select(day, Feedback.rating, func.count())
            .where(Feedback.created_at >= since)
            .group_by(day, Feedback.rating)
        )
    }
    by_day = [
        {"date": d.isoformat(), "up": rated.get((d, "up"), 0), "down": rated.get((d, "down"), 0)} for d in every_day
    ]
    up, down = sum(r["up"] for r in by_day), sum(r["down"] for r in by_day)

    m = aliased(Message)
    asked = _question_before(m)
    down_rows = db.execute(
        select(Feedback, m, asked, User)
        .join(m, m.id == Feedback.message_id)
        .join(User, User.id == Feedback.user_id)
        .where(Feedback.rating == "down", Feedback.created_at >= since)
        .order_by(Feedback.created_at.desc(), Feedback.id.desc())
        .limit(20)
    ).all()
    sources = _sources(db, [row[1].id for row in down_rows])
    thumbs_down = [
        {
            "message_id": str(msg.id),
            "when": fb.created_at.isoformat(),
            "question": question or "",
            "answer": msg.text,
            "reason": fb.reason,
            "comment": fb.comment,
            "user": person.name,
            "sources": sources.get(msg.id, []),
        }
        for fb, msg, question, person in down_rows
    ]

    am = aliased(Message)
    refused = db.execute(
        select(_question_before(am), am.created_at)
        .where(am.role == "assistant", am.abstained.is_(True), am.created_at >= since)
        .order_by(am.created_at.desc())
        .limit(5000)
    ).all()
    groups: dict[str, dict[str, Any]] = {}
    for question, when in refused:  # newest first, so the first text seen is the most recent
        if not question:
            continue
        group = groups.setdefault(
            " ".join(question.casefold().split()), {"question": question, "count": 0, "last_asked": when}
        )
        group["count"] += 1
    abstained = sorted(groups.values(), key=lambda g: (-g["count"], -g["last_asked"].timestamp()))[:10]
    for g in abstained:
        g["last_asked"] = g["last_asked"].isoformat()

    return {
        "feedback": {"up": up, "down": down, "up_share": round(up / (up + down), 4) if up + down else None,
                     "by_day": by_day},
        "thumbs_down": thumbs_down,
        "abstained": abstained,
        "eval": _latest_eval(db),
    }  # fmt: skip


def _sources(db: Db, message_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[dict[str, Any]]]:
    if not message_ids:
        return {}
    rows = db.execute(
        select(MessageSource.message_id, MessageSource.n, MessageSource.cited, Chunk.page, Document.name)
        .select_from(MessageSource)
        .outerjoin(Chunk, Chunk.id == MessageSource.chunk_id)
        .outerjoin(DocumentVersion, DocumentVersion.id == Chunk.document_version_id)
        .outerjoin(Document, Document.id == DocumentVersion.document_id)
        .where(MessageSource.message_id.in_(message_ids))
        .order_by(MessageSource.n)
    )
    out: dict[uuid.UUID, list[dict[str, Any]]] = defaultdict(list)
    for message_id, n, cited, page, name in rows:
        out[message_id].append({"n": n, "document": name or "(removed document)", "page": page, "cited": cited})
    return out


def _latest_eval(db: Db) -> dict[str, Any] | None:
    run = db.scalars(select(EvalRun).order_by(EvalRun.created_at.desc(), EvalRun.id.desc()).limit(1)).first()
    if run is None:
        return None
    stored = run.metrics or {}
    return {
        "run_id": str(run.id),
        "created_at": run.created_at.isoformat(),
        "name": stored.get("name", ""),
        "passed": stored.get("passed"),
        "metrics": {k: v for k, v in stored.items() if k not in EVAL_HIDDEN},
        "thresholds": stored.get("thresholds") or [],
    }


# ------------------------------------------------------------------ audit


def _when(value: str, field: str, *, end: bool = False) -> datetime:
    """An ISO date (the whole day) or datetime. Dates and datetimes without a zone are UTC."""
    text = value.strip().replace(" ", "+")  # a "+" in an offset can arrive as a space
    try:
        if len(text) == 10:
            d = date.fromisoformat(text)
            return datetime.combine(d + timedelta(days=1 if end else 0), time.min, tzinfo=UTC)
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(422, f"{field} must be an ISO date or datetime, like 2026-01-31.") from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


@router.get("/audit")
def audit_log(
    _: Admin,
    db: Db,
    action: str | None = None,
    user_id: uuid.UUID | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before: str | None = None,
) -> dict[str, Any]:
    query = select(AuditLog)
    if action:
        query = query.where(AuditLog.action == action)
    if user_id:
        query = query.where(AuditLog.user_id == user_id)
    if since:
        query = query.where(AuditLog.created_at >= _when(since, "since"))
    if until:
        # A bare date includes that whole day; a datetime is an exact upper bound.
        end = _when(until, "until", end=True)
        query = query.where(AuditLog.created_at < end if len(until.strip()) == 10 else AuditLog.created_at <= end)
    if before:
        query = query.where(AuditLog.created_at < _when(before, "before"))
    rows = list(db.scalars(query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit + 1)))
    more = len(rows) > limit
    rows = rows[:limit]
    ids = {r.user_id for r in rows if r.user_id}
    people = {u.id: u for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}
    items = [
        {
            "id": str(r.id),
            "when": r.created_at.isoformat(),
            "user": (
                {"id": str(r.user_id), "name": people[r.user_id].name, "email": people[r.user_id].email}
                if r.user_id in people
                else None
            ),
            "action": r.action,
            "target_type": r.target_type,
            "target_id": r.target_id,
            "details": r.details,
            "ip": r.ip,
        }
        for r in rows
    ]
    actions = sorted(db.scalars(select(AuditLog.action).distinct()))
    return {"items": items, "actions": actions, "next_before": rows[-1].created_at.isoformat() if more else None}

"""Monthly cost budgets per collection, from the usage events recorded with every answer."""

import uuid
from collections.abc import Collection as Seq
from datetime import UTC, datetime

from sqlalchemy import Float, cast, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from db.models import Collection, UsageEvent


def month_start(now: datetime) -> datetime:
    return datetime(now.year, now.month, 1, tzinfo=UTC)


def day_start(now: datetime) -> datetime:
    return datetime(now.year, now.month, now.day, tzinfo=UTC)


def spent_today(db: Session, now: datetime) -> float:
    """Estimated dollars spent today by everyone together (UTC day)."""
    return float(
        db.scalar(
            select(func.coalesce(func.sum(UsageEvent.cost_usd), 0.0)).where(UsageEvent.created_at >= day_start(now))
        )
        or 0.0
    )


def spent_this_month(db: Session, collection_ids: Seq[uuid.UUID], now: datetime) -> dict[uuid.UUID, float]:
    """Estimated dollars spent so far this month per collection. An event that searched several collections
    splits its cost evenly across them, so a total never counts the same dollar twice."""
    out: dict[uuid.UUID, float] = {}
    ids = cast(UsageEvent.collection_ids, JSONB)
    for cid in collection_ids:
        total = db.scalar(
            select(func.coalesce(func.sum(UsageEvent.cost_usd / cast(func.jsonb_array_length(ids), Float)), 0.0)).where(
                UsageEvent.created_at >= month_start(now),
                ids.contains([str(cid)]),
            )
        )
        out[cid] = float(total or 0.0)
    return out


def exhausted(db: Session, collection_ids: Seq[uuid.UUID], now: datetime) -> list[str]:
    """Names of the given collections that have a budget and have used all of it this month."""
    budgeted = {
        c.id: c
        for c in db.scalars(
            select(Collection).where(Collection.id.in_(collection_ids), Collection.monthly_budget_usd.is_not(None))
        )
    }
    if not budgeted:
        return []
    spent = spent_this_month(db, list(budgeted), now)
    return sorted(
        c.name for cid, c in budgeted.items() if c.monthly_budget_usd is not None and spent[cid] >= c.monthly_budget_usd
    )

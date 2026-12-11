"""Insert-only audit trail. Never put passwords, tokens or question text in `details`."""

import uuid
from typing import Any

from sqlalchemy.orm import Session

from db.models import AuditLog


def audit(
    db: Session,
    action: str,
    *,
    user_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: object | None = None,
    details: dict[str, Any] | None = None,
    ip: str | None = None,
) -> None:
    db.add(
        AuditLog(
            user_id=user_id,
            action=action,
            target_type=target_type,
            target_id=None if target_id is None else str(target_id),
            details=details,
            ip=ip,
        )
    )

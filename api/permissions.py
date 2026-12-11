"""The one place that decides which collections a user can read or edit.

Every query, listing and document read goes through these functions. An admin sees
everything because of their role; nobody skips the filter.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import Collection, CollectionAccess, Document, TeamMember, User

ROLE_RANK = {"reader": 1, "editor": 2, "admin": 3}


def has_role(user: User, minimum: str) -> bool:
    return ROLE_RANK.get(user.role, 0) >= ROLE_RANK[minimum]


def _granted(db: Session, user: User, levels: tuple[str, ...]) -> set[uuid.UUID]:
    team_ids = select(TeamMember.team_id).where(TeamMember.user_id == user.id)
    rows = db.execute(
        select(CollectionAccess.collection_id).where(
            CollectionAccess.level.in_(levels),
            (CollectionAccess.user_id == user.id) | (CollectionAccess.team_id.in_(team_ids)),
        )
    )
    return {r[0] for r in rows}


def readable_collections(db: Session, user: User) -> set[uuid.UUID]:
    if user.disabled:
        return set()
    if user.role == "admin":
        return set(db.scalars(select(Collection.id)))
    return _granted(db, user, ("read", "edit"))


def editable_collections(db: Session, user: User) -> set[uuid.UUID]:
    """Edit access needs both an edit grant and the editor role: a reader cannot edit."""
    if user.disabled:
        return set()
    if user.role == "admin":
        return set(db.scalars(select(Collection.id)))
    if user.role == "editor":
        return _granted(db, user, ("edit",))
    return set()


class NotVisible(Exception):
    """Something that does not exist or that the user may not see. It becomes a 404, so a
    hidden item looks the same as a missing one."""


def get_collection(db: Session, user: User, collection_id: uuid.UUID, *, edit: bool = False) -> Collection:
    allowed = editable_collections(db, user) if edit else readable_collections(db, user)
    collection = db.get(Collection, collection_id) if collection_id in allowed else None
    if collection is None:
        raise NotVisible
    return collection


def get_document(db: Session, user: User, document_id: uuid.UUID, *, edit: bool = False) -> Document:
    document = db.get(Document, document_id)
    if document is None or document.deleted_at is not None:
        raise NotVisible
    allowed = editable_collections(db, user) if edit else readable_collections(db, user)
    if document.collection_id not in allowed:
        raise NotVisible
    return document

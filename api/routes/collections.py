import uuid

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from api import permissions
from api.audit import audit
from api.deps import Admin, Db, Reader, client_ip
from api.schemas import AccessIn, CollectionIn, CollectionOut, Grantees
from db.models import Collection, CollectionAccess, Team, User

router = APIRouter()


@router.get("/collections")
def list_collections(auth: Reader, db: Db) -> list[CollectionOut]:
    readable = permissions.readable_collections(db, auth.user)
    editable = permissions.editable_collections(db, auth.user)
    rows = db.scalars(select(Collection).where(Collection.id.in_(readable)).order_by(Collection.name))
    return [CollectionOut(id=c.id, name=c.name, description=c.description, can_edit=c.id in editable) for c in rows]


@router.post("/collections", status_code=201)
def create_collection(body: CollectionIn, auth: Admin, db: Db, request: Request) -> CollectionOut:
    collection = Collection(name=body.name.strip(), description=body.description, created_by=auth.user.id)
    db.add(collection)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A collection with that name already exists.") from None
    audit(
        db,
        "collection_created",
        user_id=auth.user.id,
        target_type="collection",
        target_id=collection.id,
        ip=client_ip(request),
    )
    db.commit()
    return CollectionOut(id=collection.id, name=collection.name, description=collection.description, can_edit=True)


def _access(db: Db, collection_id: uuid.UUID) -> AccessIn:
    out = AccessIn()
    for row in db.scalars(select(CollectionAccess).where(CollectionAccess.collection_id == collection_id)):
        target: Grantees = out.edit if row.level == "edit" else out.read
        (target.user_ids if row.user_id else target.team_ids).append(row.user_id or row.team_id)  # type: ignore[arg-type]
    return out


@router.get("/collections/{collection_id}/access")
def get_access(collection_id: uuid.UUID, auth: Admin, db: Db) -> AccessIn:
    permissions.get_collection(db, auth.user, collection_id)
    return _access(db, collection_id)


@router.put("/collections/{collection_id}/access")
def set_access(collection_id: uuid.UUID, body: AccessIn, auth: Admin, db: Db, request: Request) -> AccessIn:
    permissions.get_collection(db, auth.user, collection_id)
    users = set(body.read.user_ids) | set(body.edit.user_ids)
    teams = set(body.read.team_ids) | set(body.edit.team_ids)
    if users and set(db.scalars(select(User.id).where(User.id.in_(users)))) != users:
        raise HTTPException(422, "One or more users don't exist.")
    if teams and set(db.scalars(select(Team.id).where(Team.id.in_(teams)))) != teams:
        raise HTTPException(422, "One or more teams don't exist.")
    db.execute(delete(CollectionAccess).where(CollectionAccess.collection_id == collection_id))
    for level, grantees in (("read", body.read), ("edit", body.edit)):
        for uid in dict.fromkeys(grantees.user_ids):
            db.add(CollectionAccess(collection_id=collection_id, user_id=uid, level=level))
        for tid in dict.fromkeys(grantees.team_ids):
            db.add(CollectionAccess(collection_id=collection_id, team_id=tid, level=level))
    audit(
        db,
        "access_changed",
        user_id=auth.user.id,
        target_type="collection",
        target_id=collection_id,
        ip=client_ip(request),
        details={
            "read_users": len(body.read.user_ids),
            "read_teams": len(body.read.team_ids),
            "edit_users": len(body.edit.user_ids),
            "edit_teams": len(body.edit.team_ids),
        },
    )
    db.commit()
    return _access(db, collection_id)

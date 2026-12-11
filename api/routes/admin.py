import uuid

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from api.audit import audit
from api.auth import end_sessions, issue_link
from api.deps import Admin, Db, client_ip, now_utc
from api.schemas import AdminUserOut, InviteIn, TeamIn, TeamOut, TeamPatch, UserPatch
from db.models import Team, TeamMember, User

router = APIRouter(prefix="/admin")


def _user_out(db: Db, user: User) -> AdminUserOut:
    teams = db.scalars(select(TeamMember.team_id).where(TeamMember.user_id == user.id)).all()
    return AdminUserOut(
        id=user.id,
        email=user.email,
        name=user.name,
        role=user.role,  # type: ignore[arg-type]
        totp_enabled=user.totp_enabled,
        must_change_password=user.must_change_password,
        disabled=user.disabled,
        last_login_at=user.last_login_at,
        team_ids=list(teams),
    )


def _link(token: str) -> dict[str, str]:
    return {"setup_link": f"/set-password?token={token}"}


def _active_admins(db: Db) -> int:
    return db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.disabled.is_(False))) or 0


@router.get("/users")
def list_users(_: Admin, db: Db) -> list[AdminUserOut]:
    return [_user_out(db, u) for u in db.scalars(select(User).order_by(User.email))]


@router.post("/users", status_code=201)
def invite_user(body: InviteIn, auth: Admin, db: Db, request: Request) -> dict[str, object]:
    """Create the account and return a one-time link. It is shown here once and not stored."""
    user = User(email=body.email.lower(), name=body.name.strip(), role=body.role, must_change_password=True)
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A user with that email already exists.") from None
    token = issue_link(db, request.app.state.settings, user, now_utc(request))
    audit(
        db,
        "user_invited",
        user_id=auth.user.id,
        target_type="user",
        target_id=user.id,
        ip=client_ip(request),
        details={"role": body.role},
    )
    db.commit()
    return {"user": _user_out(db, user), **_link(token)}


@router.patch("/users/{user_id}")
def update_user(user_id: uuid.UUID, body: UserPatch, auth: Admin, db: Db, request: Request) -> AdminUserOut:
    user = db.get(User, user_id, with_for_update=True)
    if user is None:
        raise HTTPException(404, "Not found.")
    losing_admin = (
        user.role == "admin" and not user.disabled and (body.role in ("editor", "reader") or body.disabled is True)
    )
    if losing_admin and _active_admins(db) <= 1:
        raise HTTPException(409, "There must always be at least one active admin.")
    changes: dict[str, object] = {}
    if body.name is not None and body.name.strip() != user.name:
        user.name = changes["name"] = body.name.strip()
    end = False
    if body.role is not None and body.role != user.role:
        changes["role"] = {"from": user.role, "to": body.role}
        user.role, end = body.role, True
    if body.disabled is not None and body.disabled != user.disabled:
        user.disabled, changes["disabled"], end = body.disabled, body.disabled, True
    if end:
        end_sessions(db, user.id)  # a changed role or a disabled account must not keep old sessions
    if changes:
        audit(
            db,
            "user_updated",
            user_id=auth.user.id,
            target_type="user",
            target_id=user.id,
            ip=client_ip(request),
            details=changes,
        )
    db.commit()
    return _user_out(db, user)


@router.post("/users/{user_id}/reset-password")
def reset_password(user_id: uuid.UUID, auth: Admin, db: Db, request: Request) -> dict[str, str]:
    user = db.get(User, user_id, with_for_update=True)
    if user is None:
        raise HTTPException(404, "Not found.")
    token = issue_link(db, request.app.state.settings, user, now_utc(request))
    user.must_change_password = True
    end_sessions(db, user.id)
    audit(
        db, "password_reset_issued", user_id=auth.user.id, target_type="user", target_id=user.id, ip=client_ip(request)
    )
    db.commit()
    return _link(token)


# ------------------------------------------------------------------ teams


def _team_out(db: Db, team: Team) -> TeamOut:
    ids = db.scalars(select(TeamMember.user_id).where(TeamMember.team_id == team.id)).all()
    return TeamOut(id=team.id, name=team.name, member_ids=list(ids))


def _set_members(db: Db, team: Team, member_ids: list[uuid.UUID]) -> None:
    wanted = set(member_ids)
    found = set(db.scalars(select(User.id).where(User.id.in_(wanted)))) if wanted else set()
    if found != wanted:
        raise HTTPException(422, "One or more members don't exist.")
    db.execute(delete(TeamMember).where(TeamMember.team_id == team.id))
    db.add_all(TeamMember(team_id=team.id, user_id=uid) for uid in wanted)


@router.get("/teams")
def list_teams(_: Admin, db: Db) -> list[TeamOut]:
    return [_team_out(db, t) for t in db.scalars(select(Team).order_by(Team.name))]


@router.post("/teams", status_code=201)
def create_team(body: TeamIn, auth: Admin, db: Db, request: Request) -> TeamOut:
    team = Team(name=body.name.strip())
    db.add(team)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A team with that name already exists.") from None
    _set_members(db, team, body.member_ids)
    audit(db, "team_created", user_id=auth.user.id, target_type="team", target_id=team.id, ip=client_ip(request))
    db.commit()
    return _team_out(db, team)


@router.patch("/teams/{team_id}")
def update_team(team_id: uuid.UUID, body: TeamPatch, auth: Admin, db: Db, request: Request) -> TeamOut:
    team = db.get(Team, team_id)
    if team is None:
        raise HTTPException(404, "Not found.")
    if body.name is not None:
        team.name = body.name.strip()
    if body.member_ids is not None:
        _set_members(db, team, body.member_ids)
    audit(db, "team_updated", user_id=auth.user.id, target_type="team", target_id=team.id, ip=client_ip(request))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A team with that name already exists.") from None
    return _team_out(db, team)


@router.delete("/teams/{team_id}", status_code=204)
def delete_team(team_id: uuid.UUID, auth: Admin, db: Db, request: Request) -> None:
    team = db.get(Team, team_id)
    if team is None:
        raise HTTPException(404, "Not found.")
    audit(
        db,
        "team_deleted",
        user_id=auth.user.id,
        target_type="team",
        target_id=team.id,
        ip=client_ip(request),
        details={"name": team.name},
    )
    db.delete(team)  # grants and memberships go with it (ON DELETE CASCADE)
    db.commit()

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

Role = Literal["admin", "editor", "reader"]


class LoginIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=1024)
    code: str | None = Field(default=None, max_length=16)


class PasswordChangeIn(BaseModel):
    current_password: str = Field(max_length=1024)
    new_password: str = Field(max_length=1024)


class SetPasswordIn(BaseModel):
    token: str = Field(max_length=200)
    new_password: str = Field(max_length=1024)


class CodeIn(BaseModel):
    code: str = Field(max_length=16)


class PasswordIn(BaseModel):
    password: str = Field(max_length=1024)


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    name: str
    role: Role
    totp_enabled: bool
    must_change_password: bool


class AdminUserOut(UserOut):
    disabled: bool
    last_login_at: datetime | None
    team_ids: list[uuid.UUID]


class InviteIn(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=200)
    role: Role = "reader"


class UserPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    role: Role | None = None
    disabled: bool | None = None


class TeamIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    member_ids: list[uuid.UUID] = []


class TeamPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    member_ids: list[uuid.UUID] | None = None


class TeamOut(BaseModel):
    id: uuid.UUID
    name: str
    member_ids: list[uuid.UUID]


class CollectionIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    monthly_budget_usd: float | None = Field(default=None, ge=0, le=1_000_000)


class CollectionPatch(BaseModel):
    """Only the fields that are sent change; send `monthly_budget_usd: null` to remove the budget."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    monthly_budget_usd: float | None = Field(default=None, ge=0, le=1_000_000)


class CollectionOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    can_edit: bool
    monthly_budget_usd: float | None = None
    spent_usd: float | None = None  # this month's estimate; shown to admins only


class Grantees(BaseModel):
    user_ids: list[uuid.UUID] = []
    team_ids: list[uuid.UUID] = []


class AccessIn(BaseModel):
    read: Grantees = Grantees()
    edit: Grantees = Grantees()

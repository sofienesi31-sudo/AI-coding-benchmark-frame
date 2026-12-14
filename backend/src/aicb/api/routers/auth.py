"""Authentication and user management."""

from __future__ import annotations

import threading
import time
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from aicb.api.deps import AdminUser, CurrentUser, Db, Page, paginate, parse_uuid
from aicb.api.errors import ApiError
from aicb.auth import create_token, hash_password, verify_password
from aicb.config import get_settings
from aicb.db.models import User

router = APIRouter(tags=["auth"])

_failures: dict[str, list[float]] = {}
_lock = threading.Lock()
_WINDOW_S = 900.0


def _check_rate(email: str) -> None:
    now = time.monotonic()
    with _lock:
        recent = [t for t in _failures.get(email, []) if now - t < _WINDOW_S]
        _failures[email] = recent
        if len(recent) >= get_settings().login_max_failures:
            raise ApiError(429, "too_many_attempts", "too many failed logins; try again later")


def _record_failure(email: str) -> None:
    with _lock:
        _failures.setdefault(email, []).append(time.monotonic())


def user_out(u: User) -> dict[str, Any]:
    return {
        "id": str(u.id),
        "email": u.email,
        "display_name": u.display_name,
        "role": u.role,
        "is_active": u.is_active,
        "created_at": u.created_at.isoformat(),
    }


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)


def _login(db: Db, email: str, password: str) -> dict[str, Any]:
    email = email.strip().lower()
    _check_rate(email)
    user = db.scalar(select(User).where(func.lower(User.email) == email))
    if user is None or not user.is_active or not verify_password(password, user.password_hash):
        _record_failure(email)
        raise ApiError(401, "invalid_credentials", "email or password is incorrect")
    token, expires_in = create_token(str(user.id), user.role)
    return {"access_token": token, "token_type": "bearer", "expires_in": expires_in, "user": user_out(user)}


@router.post("/auth/token", summary="OAuth2 password flow (form fields username/password)")
def token(db: Db, form: Annotated[OAuth2PasswordRequestForm, Depends()]) -> dict[str, Any]:
    return _login(db, form.username, form.password)


@router.post("/auth/login")
def login(db: Db, body: LoginIn) -> dict[str, Any]:
    return _login(db, body.email, body.password)


@router.get("/auth/me")
def me(user: CurrentUser) -> dict[str, Any]:
    return user_out(user)


class UserIn(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$")
    display_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=8, max_length=256)
    role: Literal["admin", "reviewer", "viewer"] = "viewer"


class UserPatch(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    role: Literal["admin", "reviewer", "viewer"] | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=256)


@router.get("/users")
def list_users(db: Db, _: AdminUser, page: Page) -> dict[str, Any]:
    return paginate(db, select(User).order_by(User.created_at), page, user_out)


@router.post("/users", status_code=status.HTTP_201_CREATED)
def create_user(db: Db, _: AdminUser, body: UserIn) -> dict[str, Any]:
    email = body.email.strip().lower()
    if db.scalar(select(User).where(func.lower(User.email) == email)):
        raise ApiError(409, "conflict", "a user with this email already exists")
    user = User(email=email, display_name=body.display_name, password_hash=hash_password(body.password), role=body.role)
    db.add(user)
    db.commit()
    return user_out(user)


@router.patch("/users/{user_id}")
def update_user(db: Db, admin: AdminUser, user_id: str, body: UserPatch) -> dict[str, Any]:
    user = db.get(User, parse_uuid(user_id))
    if user is None:
        raise ApiError(404, "not_found", "user not found")
    if user.id == admin.id and (body.role not in (None, "admin") or body.is_active is False):
        raise ApiError(409, "conflict", "you cannot demote or deactivate yourself")
    for field in ("display_name", "role", "is_active"):
        value = getattr(body, field)
        if value is not None:
            setattr(user, field, value)
    if body.password:
        user.password_hash = hash_password(body.password)
    db.commit()
    return user_out(user)

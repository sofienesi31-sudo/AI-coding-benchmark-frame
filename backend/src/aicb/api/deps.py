"""Request dependencies: database session, authentication, authorisation, pagination."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from typing import Annotated, Any

import jwt
from fastapi import Depends, Query
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from aicb.api.errors import ApiError
from aicb.auth import decode_token
from aicb.db.models import User
from aicb.db.session import new_session

oauth2 = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token", auto_error=False)


def get_db() -> Iterator[Session]:
    session = new_session()
    try:
        yield session
    finally:
        session.close()


Db = Annotated[Session, Depends(get_db)]


def current_user(db: Db, token: Annotated[str | None, Depends(oauth2)]) -> User:
    if not token:
        raise ApiError(401, "not_authenticated", "missing bearer token")
    try:
        payload = decode_token(token)
        user_id = uuid.UUID(payload["sub"])
    except (jwt.PyJWTError, ValueError, KeyError) as exc:
        raise ApiError(401, "invalid_token", "token is invalid or expired") from exc
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise ApiError(401, "invalid_token", "user not found or inactive")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def require(*roles: str) -> Callable[[User], User]:
    def check(user: CurrentUser) -> User:
        if user.role not in roles:
            raise ApiError(403, "forbidden", f"requires role: {' or '.join(roles)}")
        return user

    return check


AdminUser = Annotated[User, Depends(require("admin"))]
ReviewerUser = Annotated[User, Depends(require("admin", "reviewer"))]
ViewerOrAdmin = Annotated[User, Depends(require("admin", "viewer"))]


class PageParams:
    def __init__(self, page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=200)) -> None:
        self.page = page
        self.page_size = page_size

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


Page = Annotated[PageParams, Depends()]


def paginate(db: Session, query: Any, page: PageParams, serialize: Callable[[Any], Any]) -> dict[str, Any]:
    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    items = db.scalars(query.offset(page.offset).limit(page.page_size)).all()
    return {
        "items": [serialize(i) for i in items],
        "page": page.page,
        "page_size": page.page_size,
        "total": total,
        "pages": (total + page.page_size - 1) // page.page_size,
    }


def parse_uuid(value: str, what: str = "id") -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise ApiError(422, "invalid_id", f"{what} must be a UUID") from exc

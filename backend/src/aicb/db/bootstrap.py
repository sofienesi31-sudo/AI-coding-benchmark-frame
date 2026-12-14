"""Create tables, the first admin account and import the latest compiled dataset."""

from __future__ import annotations

import secrets
from typing import Any

from sqlalchemy import select

from aicb.auth import hash_password
from aicb.config import get_settings
from aicb.dataset.loader import latest_compiled
from aicb.db.importer import import_dataset
from aicb.db.models import Base, User
from aicb.db.session import get_engine, session_scope


def create_schema(url: str | None = None) -> None:
    Base.metadata.create_all(get_engine(url))


def bootstrap(import_dataset_files: bool = True, url: str | None = None) -> dict[str, Any]:
    settings = get_settings()
    create_schema(url)
    summary: dict[str, Any] = {"database": _redact(url or settings.database_url)}
    with session_scope(url) as session:
        if session.scalar(select(User).limit(1)) is None:
            email = settings.bootstrap_admin_email or "admin@aicb.local"
            if settings.bootstrap_admin_password is not None:
                password = settings.bootstrap_admin_password.get_secret_value()
                summary["admin"] = {"email": email, "password": "(from AICB_BOOTSTRAP_ADMIN_PASSWORD)"}
            else:
                if settings.env == "production":
                    raise RuntimeError(
                        "set AICB_BOOTSTRAP_ADMIN_EMAIL/PASSWORD to create the first admin in production"
                    )
                password = secrets.token_urlsafe(12)
                summary["admin"] = {
                    "email": email,
                    "password": password,
                    "note": "generated once; change it or set AICB_BOOTSTRAP_ADMIN_PASSWORD",
                }
            session.add(
                User(email=email, display_name="Administrator", password_hash=hash_password(password), role="admin")
            )
        if import_dataset_files:
            path = latest_compiled(settings.dataset_dir / "compiled")
            summary["dataset"] = (
                import_dataset(session, path) if path else "no compiled dataset found; run `aicb dataset build`"
            )
    return summary


def _redact(url: str) -> str:
    if "@" in url and "://" in url:
        scheme, rest = url.split("://", 1)
        return f"{scheme}://***@{rest.split('@', 1)[1]}"
    return url

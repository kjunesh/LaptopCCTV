"""Administrator-only user management."""

from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..database import audit
from ..models import User
from ..security import (
    AuthContext,
    hash_password,
    require_admin,
    require_admin_csrf,
    validate_password_strength,
)
from ..utils import utcnow
from .common import audit_action, get_services, user_dict

LOG = logging.getLogger("laptopcctv.api.users")
router = APIRouter(tags=["users"])


class UserCreate(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=10, max_length=128)
    role: str = "viewer"


class UserUpdate(BaseModel):
    role: Optional[str] = None
    is_active: Optional[bool] = None


class PasswordReset(BaseModel):
    password: str = Field(min_length=10, max_length=128)


def _admin_count(db, exclude: Optional[int] = None) -> int:  # type: ignore[no-untyped-def]
    stmt = select(func.count(User.id)).where(User.role == "admin", User.is_active.is_(True))
    if exclude is not None:
        stmt = stmt.where(User.id != exclude)
    return int(db.scalar(stmt) or 0)


@router.get("/api/users")
def list_users(
    request: Request, _user: AuthContext = Depends(require_admin)
) -> dict[str, Any]:
    services = get_services(request)
    with services.db.session() as db:
        rows = db.scalars(select(User).order_by(User.created_at.asc())).all()
    return {"items": [user_dict(row) for row in rows], "roles": ["admin", "viewer"]}


@router.post("/api/users")
def create_user(
    payload: UserCreate,
    request: Request,
    auth: AuthContext = Depends(require_admin_csrf),
) -> dict[str, Any]:
    services = get_services(request)
    try:
        user = services.security.create_user(payload.username, payload.password, payload.role)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit_action(request, "user.created", f"Created {user.username} ({user.role})")
    with services.db.session() as db:
        row = db.get(User, user.id)
        return {"ok": True, "user": user_dict(row) if row else {"id": user.id}}


@router.patch("/api/users/{user_id}")
def update_user(
    user_id: int,
    payload: UserUpdate,
    request: Request,
    auth: AuthContext = Depends(require_admin_csrf),
) -> dict[str, Any]:
    services = get_services(request)
    if payload.role is not None and payload.role not in {"admin", "viewer"}:
        raise HTTPException(status_code=400, detail="Role must be admin or viewer")
    with services.db.session() as db:
        row = db.get(User, user_id)
        if row is None:
            raise HTTPException(status_code=404, detail="User not found")
        if user_id == auth.user_id and payload.is_active is False:
            raise HTTPException(status_code=400, detail="You cannot deactivate your own account")
        if (
            row.role == "admin"
            and row.is_active
            and (payload.role == "viewer" or payload.is_active is False)
            and _admin_count(db, exclude=user_id) == 0
        ):
            raise HTTPException(status_code=400, detail="At least one active administrator is required")
        if payload.role is not None:
            row.role = payload.role
        if payload.is_active is not None:
            row.is_active = payload.is_active
        db.flush()
        result = user_dict(row)
    if payload.is_active is False or payload.role is not None:
        services.security.revoke_user_sessions(user_id, except_session_id=auth.session_id if user_id == auth.user_id else None)
    audit_action(request, "user.updated", f"Updated {result['username']} role={result['role']} active={result['is_active']}")
    return {"ok": True, "user": result}


@router.post("/api/users/{user_id}/password")
def reset_password(
    user_id: int,
    payload: PasswordReset,
    request: Request,
    auth: AuthContext = Depends(require_admin_csrf),
) -> dict[str, Any]:
    services = get_services(request)
    with services.db.session() as db:
        row = db.get(User, user_id)
        if row is None:
            raise HTTPException(status_code=404, detail="User not found")
        try:
            validate_password_strength(payload.password, row.username)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        row.password_hash = hash_password(payload.password)
        row.password_changed_at = utcnow()
        username = row.username
    services.security.revoke_user_sessions(
        user_id, except_session_id=auth.session_id if user_id == auth.user_id else None
    )
    audit_action(request, "user.password_reset", f"Password reset for {username}")
    return {"ok": True}


@router.delete("/api/users/{user_id}")
def delete_user(
    user_id: int,
    request: Request,
    auth: AuthContext = Depends(require_admin_csrf),
) -> dict[str, Any]:
    services = get_services(request)
    if user_id == auth.user_id:
        raise HTTPException(status_code=400, detail="You cannot delete your own account")
    with services.db.session() as db:
        row = db.get(User, user_id)
        if row is None:
            raise HTTPException(status_code=404, detail="User not found")
        if row.role == "admin" and row.is_active and _admin_count(db, exclude=user_id) == 0:
            raise HTTPException(status_code=400, detail="At least one active administrator is required")
        username = row.username
        db.delete(row)
    audit_action(request, "user.deleted", f"Deleted {username}")
    return {"ok": True}

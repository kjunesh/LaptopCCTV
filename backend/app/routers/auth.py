"""Authentication, first-run setup and session endpoints."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..config import clear_setup_token
from ..database import audit
from ..models import User
from ..security import (
    AuthContext,
    CSRF_HEADER,
    hash_password,
    require_admin_csrf,
    require_csrf,
    validate_password_strength,
    verify_password,
    DUMMY_HASH,
)
from ..utils import utcnow
from .common import audit_action, get_services, user_dict

LOG = logging.getLogger("laptopcctv.auth")
router = APIRouter(tags=["auth"])


class LoginPayload(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class SetupPayload(BaseModel):
    token: str = Field(min_length=1, max_length=200)
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=10, max_length=128)
    confirm: str = Field(min_length=1, max_length=128)


class PasswordPayload(BaseModel):
    current: str = Field(min_length=1, max_length=128)
    new: str = Field(min_length=10, max_length=128)


@router.get("/api/auth/session")
def auth_session(request: Request) -> dict:
    services = get_services(request)
    auth: Optional[AuthContext] = getattr(request.state, "auth", None)
    has_users = services.security.has_users()
    payload = {
        "authenticated": auth is not None,
        "setup_required": not has_users,
        "version": services.version,
        "public_url": services.startup.public_url,
    }
    if auth is not None:
        payload.update(
            {
                "user": {"id": auth.user_id, "username": auth.username, "role": auth.role},
                "csrf_token": auth.csrf_token,
                "csrf_header": CSRF_HEADER,
            }
        )
    return payload


@router.post("/api/auth/login")
def login(payload: LoginPayload, request: Request, response: Response) -> dict:
    services = get_services(request)
    if not services.security.has_users():
        raise HTTPException(status_code=409, detail="Setup has not been completed")
    ip = services.security.client_ip(request)
    retry_after = services.security.login_retry_after(ip)
    if retry_after > 0:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many failed login attempts. Try again in {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )

    username = payload.username.strip()
    with services.db.session() as db:
        user = db.scalar(select(User).where(User.username == username))
        active = bool(user and user.is_active)
        stored_hash = user.password_hash if user else DUMMY_HASH
        user_id = user.id if user else None
        actual_username = user.username if user else username
        role_value = user.role if user else "viewer"
    password_ok = verify_password(payload.password, stored_hash)
    if not (user_id and active and password_ok):
        services.security.record_login(ip, username, False)
        try:
            with services.db.session() as db:
                audit(db, "login.failed", username=username[:64], ip=ip, detail="Invalid credentials")
        except Exception:
            pass
        LOG.warning("Failed login for %r from %s", username[:64], ip or "unknown")
        raise HTTPException(status_code=401, detail="Invalid username or password")

    services.security.record_login(ip, username, True)
    try:
        with services.db.session() as db:
            row = db.get(User, user_id)
            if row is not None:
                row.last_login_at = utcnow()
            audit(db, "login.success", user=row, ip=ip)
    except Exception:
        LOG.exception("Could not update last login time")
    token, session = services.security.create_session(user_id, request)
    services.security.set_session_cookie(response, token)
    LOG.info("User %r logged in from %s", actual_username, ip or "unknown")
    auth = AuthContext(
        user_id=user_id,
        username=actual_username,
        role=role_value,
        csrf_token=session.csrf_token,
        session_id=session.id,
    )
    return {
        "ok": True,
        "redirect": "/dashboard",
        "user": {"id": auth.user_id, "username": auth.username, "role": auth.role},
        "csrf_token": auth.csrf_token,
        "csrf_header": CSRF_HEADER,
    }


@router.post("/api/auth/logout")
def logout(
    request: Request,
    response: Response,
    auth: AuthContext = Depends(require_csrf),
) -> dict:
    services = get_services(request)
    audit_action(request, "logout")
    services.security.revoke_session(auth.session_id)
    services.security.clear_session_cookie(response)
    return {"ok": True}


@router.post("/api/auth/password")
def change_password(
    payload: PasswordPayload,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
) -> dict:
    services = get_services(request)
    if payload.new != payload.new.strip() or len(payload.new) > 128:
        raise HTTPException(status_code=400, detail="Invalid new password")
    with services.db.session() as db:
        user = db.get(User, auth.user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User not found")
        if not verify_password(payload.current, user.password_hash):
            raise HTTPException(status_code=400, detail="Current password is incorrect")
        try:
            validate_password_strength(payload.new, user.username)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if verify_password(payload.new, user.password_hash):
            raise HTTPException(status_code=400, detail="New password must differ from the current one")
        user.password_hash = hash_password(payload.new)
        user.password_changed_at = utcnow()
    services.security.revoke_user_sessions(auth.user_id, except_session_id=auth.session_id)
    audit_action(request, "password.changed", "Password changed by the user")
    return {"ok": True}


# --------------------------------------------------------------------- setup
@router.get("/api/setup/info")
def setup_info(request: Request) -> dict:
    services = get_services(request)
    required = not services.security.has_users()
    info = {
        "setup_required": required,
        "token_path": str(services.paths.setup_token_file),
        "data_dir": str(services.paths.data_dir),
        "version": services.version,
    }
    if required:
        # Create the token eagerly so the installer can display it.
        services.security.setup_token()
        if services.security.client_ip(request) not in {"127.0.0.1", "::1", "localhost"}:
            info["token_path"] = "config/setup_token.txt"
    return info


@router.post("/api/setup")
def complete_setup(payload: SetupPayload, request: Request, response: Response) -> dict:
    services = get_services(request)
    if services.security.has_users():
        raise HTTPException(status_code=409, detail="Setup has already been completed")
    ip = services.security.client_ip(request)
    if not services.security.validate_setup_token(payload.token.strip()):
        try:
            with services.db.session() as db:
                audit(db, "setup.failed", username=payload.username[:64], ip=ip, detail="Invalid setup token")
        except Exception:
            pass
        raise HTTPException(status_code=403, detail="Invalid setup token")
    if payload.password != payload.confirm:
        raise HTTPException(status_code=400, detail="Passwords do not match")
    try:
        user = services.security.create_user(
            payload.username, payload.password, role="admin", must_be_first=True
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    token, session = services.security.create_session(user.id, request)
    services.security.set_session_cookie(response, token)
    clear_setup_token(services.paths)
    try:
        with services.db.session() as db:
            audit(db, "setup.completed", username=user.username, ip=ip, detail="Initial administrator created")
    except Exception:
        LOG.exception("Could not audit setup completion")
    LOG.info("Initial administrator %r created from %s", user.username, ip or "unknown")
    return {
        "ok": True,
        "redirect": "/dashboard",
        "user": {"id": user.id, "username": user.username, "role": user.role},
        "csrf_token": session.csrf_token,
        "csrf_header": CSRF_HEADER,
    }

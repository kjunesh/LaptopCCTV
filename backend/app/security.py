"""Authentication, sessions, CSRF, IP allow-listing and login throttling."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import os
import secrets
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import urlparse

import bcrypt
from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy import delete, func, select

from .config import AppPaths, StartupConfig, get_or_create_setup_token, is_https
from .database import Database
from .models import AuthSession, LoginAttempt, User
from .settings_store import SettingsStore
from .utils import client_ip_from_headers, is_loopback, utcnow

LOG = logging.getLogger("laptopcctv.security")

SESSION_COOKIE = "laptopcctv_session"
CSRF_HEADER = "x-csrf-token"
ABSOLUTE_SESSION_DAYS = 7
_BCRYPT_ROUNDS = max(4, int(os.getenv("LAPTOP_CCTV_BCRYPT_ROUNDS", "12")))


def _prehash(password: str) -> bytes:
    # bcrypt only uses 72 bytes; pre-hashing keeps long passphrases secure.
    return hashlib.sha256(password.encode("utf-8")).digest()


def hash_password(password: str) -> str:
    return bcrypt.hashpw(_prehash(password), bcrypt.gensalt(rounds=_BCRYPT_ROUNDS)).decode("ascii")


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        return bcrypt.checkpw(_prehash(password), stored_hash.encode("ascii"))
    except (ValueError, TypeError):
        return False


# Used to equalize timing when a username does not exist.
DUMMY_HASH = bcrypt.hashpw(_prehash("laptopcctv-dummy-password"), bcrypt.gensalt(rounds=_BCRYPT_ROUNDS)).decode("ascii")


def validate_password_strength(password: str, username: str = "") -> None:
    if len(password) < 10:
        raise ValueError("Password must be at least 10 characters")
    if len(password) > 128:
        raise ValueError("Password must be at most 128 characters")
    if not any(ch.isalpha() for ch in password) or not any(ch.isdigit() for ch in password):
        raise ValueError("Password must contain at least one letter and one digit")
    if username and username.lower() in password.lower():
        raise ValueError("Password must not contain the username")


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class AuthContext:
    user_id: int
    username: str
    role: str
    csrf_token: str
    session_id: int

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


class SecurityService:
    def __init__(
        self,
        db: Database,
        startup: StartupConfig,
        paths: AppPaths,
        settings: SettingsStore,
    ) -> None:
        self.db = db
        self.startup = startup
        self.paths = paths
        self.settings = settings
        self.cookie_secure = is_https(startup)
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ users
    def user_count(self) -> int:
        with self.db.session() as session:
            return int(session.scalar(select(func.count(User.id))) or 0)

    def has_users(self) -> bool:
        return self.user_count() > 0

    def setup_token(self) -> str:
        return get_or_create_setup_token(self.paths)

    def validate_setup_token(self, provided: str) -> bool:
        if self.has_users():
            return False
        expected = self.setup_token()
        return bool(provided) and hmac.compare_digest(provided, expected)

    def create_user(
        self,
        username: str,
        password: str,
        role: str = "admin",
        *,
        must_be_first: bool = False,
    ) -> User:
        username = username.strip()
        if not username or len(username) > 64 or not username.replace("_", "").replace("-", "").replace(".", "").isalnum():
            raise ValueError("Username must be 1-64 characters (letters, numbers, . _ -)")
        if role not in {"admin", "viewer"}:
            raise ValueError("Role must be admin or viewer")
        validate_password_strength(password, username)
        with self._lock, self.db.session() as session:
            existing = session.scalar(select(User).where(func.lower(User.username) == username.lower()))
            if existing:
                raise ValueError("That username already exists")
            count = int(session.scalar(select(func.count(User.id))) or 0)
            if must_be_first and count:
                raise ValueError("Setup has already been completed")
            if count == 0:
                role = "admin"
            user = User(
                username=username,
                password_hash=hash_password(password),
                role=role,
                is_active=True,
                created_at=utcnow(),
                password_changed_at=utcnow(),
            )
            session.add(user)
            session.flush()
            user_id = user.id
            username_value = user.username
            role_value = user.role
        return User(id=user_id, username=username_value, role=role_value, is_active=True)

    # --------------------------------------------------------------- sessions
    def create_session(self, user_id: int, request: Request) -> tuple[str, AuthSession]:
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        now = utcnow()
        hours = self.settings.get().security.session_hours
        expires = now + timedelta(hours=hours)
        ip = self.client_ip(request)
        user_agent = (request.headers.get("user-agent") or "")[:300]
        with self.db.session() as session:
            # Only remove expired sessions: evicting live ones logs the user
            # out whenever another client (e.g. the guard) signs in.
            stale = session.scalars(
                select(AuthSession)
                .where(AuthSession.user_id == user_id, AuthSession.expires_at <= now)
            ).all()
            for row in stale:
                session.delete(row)
            row = AuthSession(
                token_hash=token_hash(token),
                csrf_token=csrf,
                user_id=user_id,
                created_at=now,
                expires_at=expires,
                last_seen_at=now,
                ip=ip,
                user_agent=user_agent,
            )
            session.add(row)
            session.flush()
            session_id = row.id
        return token, AuthSession(
            id=session_id,
            token_hash=token_hash(token),
            csrf_token=csrf,
            user_id=user_id,
            created_at=now,
            expires_at=expires,
            last_seen_at=now,
            ip=ip,
            user_agent=user_agent,
        )

    def set_session_cookie(self, response: Response, token: str) -> None:
        hours = self.settings.get().security.session_hours
        response.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=hours * 3600,
            httponly=True,
            secure=self.cookie_secure,
            samesite="lax",
            path="/",
        )

    def clear_session_cookie(self, response: Response) -> None:
        response.delete_cookie(SESSION_COOKIE, path="/", secure=self.cookie_secure, httponly=True, samesite="lax")

    def session_from_request(self, request: Request) -> Optional[AuthContext]:
        token = request.cookies.get(SESSION_COOKIE)
        if not token:
            return None
        return self.session_from_token(token)

    def session_from_token(self, token: str) -> Optional[AuthContext]:
        """Validate a raw session token (used by HTTP cookies and WebSockets)."""

        if not token:
            return None
        now = utcnow()
        hashed = token_hash(token)
        with self.db.session() as session:
            row = session.scalar(select(AuthSession).where(AuthSession.token_hash == hashed))
            if row is None:
                return None
            if row.expires_at <= now or row.created_at + timedelta(days=ABSOLUTE_SESSION_DAYS) <= now:
                session.delete(row)
                return None
            user = session.get(User, row.user_id)
            if user is None or not user.is_active:
                session.delete(row)
                return None
            # Sliding expiration, capped at the absolute session lifetime.
            if (now - row.last_seen_at).total_seconds() > 60:
                row.last_seen_at = now
                hours = self.settings.get().security.session_hours
                row.expires_at = min(now + timedelta(hours=hours), row.created_at + timedelta(days=ABSOLUTE_SESSION_DAYS))
            return AuthContext(
                user_id=user.id,
                username=user.username,
                role=user.role,
                csrf_token=row.csrf_token,
                session_id=row.id,
            )

    def revoke_session(self, session_id: int) -> None:
        with self.db.session() as session:
            row = session.get(AuthSession, session_id)
            if row:
                session.delete(row)

    def revoke_user_sessions(self, user_id: int, *, except_session_id: Optional[int] = None) -> None:
        with self.db.session() as session:
            stmt = delete(AuthSession).where(AuthSession.user_id == user_id)
            if except_session_id is not None:
                stmt = stmt.where(AuthSession.id != except_session_id)
            session.execute(stmt)

    # ------------------------------------------------------------- rate limit
    def login_retry_after(self, ip: str) -> int:
        settings = self.settings.get().security
        window_start = utcnow() - timedelta(minutes=settings.login_window_minutes)
        with self.db.session() as session:
            failures = session.scalars(
                select(LoginAttempt)
                .where(
                    LoginAttempt.ip == ip,
                    LoginAttempt.success.is_(False),
                    LoginAttempt.attempted_at >= window_start,
                )
                .order_by(LoginAttempt.attempted_at.asc())
            ).all()
        if len(failures) < settings.login_max_attempts:
            return 0
        unlock_at = failures[0].attempted_at + timedelta(minutes=settings.login_window_minutes)
        return max(1, int((unlock_at - utcnow()).total_seconds()))

    def record_login(self, ip: str, username: str, success: bool) -> None:
        with self.db.session() as session:
            session.add(LoginAttempt(ip=ip, username=username[:64], success=success, attempted_at=utcnow()))
            if success:
                session.execute(
                    delete(LoginAttempt).where(LoginAttempt.ip == ip, LoginAttempt.success.is_(False))
                )
            # Keep the table small on long-running installations.
            session.execute(
                delete(LoginAttempt).where(LoginAttempt.attempted_at < utcnow() - timedelta(days=30))
            )

    # -------------------------------------------------------------------- IPs
    def client_ip(self, request: Request) -> str:
        return client_ip_from_headers(
            {k.lower(): v for k, v in request.headers.items()},
            request.client.host if request.client else "",
            self.startup.trust_proxy,
        )

    def ip_allowed(self, ip: str) -> bool:
        whitelist = self.settings.get().security.ip_whitelist
        if not whitelist or is_loopback(ip):
            return True
        candidate = ip
        if candidate.startswith("::ffff:"):
            candidate = candidate[7:]
        try:
            address = ipaddress.ip_address(candidate)
        except ValueError:
            return False
        for entry in whitelist:
            try:
                if address in ipaddress.ip_network(entry, strict=False):
                    return True
            except ValueError:
                continue
        return False

    def origin_allowed(self, origin: str, host: str, forwarded_host: str = "") -> bool:
        if not origin:
            return True
        try:
            origin_netloc = urlparse(origin).netloc.lower()
        except ValueError:
            return False
        allowed = {host.lower()}
        if self.startup.public_url:
            public_netloc = urlparse(self.startup.public_url).netloc.lower()
            if public_netloc:
                allowed.add(public_netloc)
        if self.startup.trust_proxy and forwarded_host:
            allowed.add(forwarded_host.split(",", 1)[0].strip().lower())
        return bool(origin_netloc) and origin_netloc in allowed

    def same_origin(self, request: Request) -> bool:
        return self.origin_allowed(
            request.headers.get("origin", ""),
            request.headers.get("host", ""),
            request.headers.get("x-forwarded-host", ""),
        )

    # ---------------------------------------------------------------- cleanup
    def cleanup(self) -> None:
        now = utcnow()
        with self.db.session() as session:
            session.execute(delete(AuthSession).where(AuthSession.expires_at < now))
            session.execute(delete(LoginAttempt).where(LoginAttempt.attempted_at < now - timedelta(days=30)))


# --------------------------------------------------------------------- deps
def get_current_user(request: Request) -> AuthContext:
    auth: Optional[AuthContext] = getattr(request.state, "auth", None)
    if auth is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    return auth


def require_admin(user: AuthContext = Depends(get_current_user)) -> AuthContext:
    if not user.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrator access required")
    return user


def require_csrf(request: Request, user: AuthContext = Depends(get_current_user)) -> AuthContext:
    provided = request.headers.get(CSRF_HEADER, "")
    if not provided or not hmac.compare_digest(provided, user.csrf_token):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid or missing CSRF token")
    return user


def require_admin_csrf(request: Request, user: AuthContext = Depends(require_admin)) -> AuthContext:
    provided = request.headers.get(CSRF_HEADER, "")
    if not provided or not hmac.compare_digest(provided, user.csrf_token):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid or missing CSRF token")
    return user


def security_headers(is_https_site: bool) -> dict[str, str]:
    csp = (
        "default-src 'self'; "
        "img-src 'self' data: blob:; "
        "media-src 'self' blob:; "
        "connect-src 'self' ws: wss:; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "font-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
    )
    headers = {
        "Content-Security-Policy": csp,
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "X-Robots-Tag": "noindex, nofollow, noarchive",
        "Permissions-Policy": "camera=(), geolocation=(), payment=(), microphone=(self)",
        "Cross-Origin-Opener-Policy": "same-origin",
    }
    if is_https_site:
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return headers

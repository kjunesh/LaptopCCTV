"""SQLite engine/session management and audit helpers."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Iterator, Optional

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from .models import AuditLog, Base, User, Camera, CameraProfile, CameraGroup, Schedule, ActionRule, CloudBackup, Webhook

LOG = logging.getLogger("laptopcctv.database")


def _sqlite_on_connect(dbapi_connection, _record) -> None:  # type: ignore[no-untyped-def]
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
        except Exception:
            # In-memory databases used by tests do not support WAL.
            pass
        cursor.execute("PRAGMA synchronous=NORMAL")
    finally:
        cursor.close()


class Database:
    def __init__(self, url: str, echo: bool = False) -> None:
        kwargs: dict = {"echo": echo, "pool_pre_ping": True, "future": True}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
            if ":memory:" in url:
                kwargs["poolclass"] = StaticPool
        self.url = url
        self.engine: Engine = create_engine(url, **kwargs)
        if url.startswith("sqlite"):
            event.listen(self.engine, "connect", _sqlite_on_connect)
        self.SessionLocal = sessionmaker(
            bind=self.engine, autoflush=False, autocommit=False, expire_on_commit=False
        )

    def create_schema(self) -> None:
        Base.metadata.create_all(self.engine)
        LOG.info("Database schema ready at %s", self.url)

    def check(self) -> bool:
        try:
            with self.engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            return True
        except Exception:  # pragma: no cover - depends on SQLite state
            LOG.exception("Database health check failed")
            return False

    @contextmanager
    def session(self) -> Iterator[Session]:
        session = self.SessionLocal()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def dispose(self) -> None:
        self.engine.dispose()


def audit(
    db: Session,
    action: str,
    *,
    user: Optional[User] = None,
    username: str = "",
    ip: str = "",
    detail: str = "",
) -> None:
    """Add an audit row to the caller's transaction."""

    db.add(
        AuditLog(
            user_id=user.id if user else None,
            username=username or (user.username if user else ""),
            ip=ip or "",
            action=action[:64],
            detail=detail[:4000],
        )
    )

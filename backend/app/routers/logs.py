"""Application log tailing, downloads and audit trail."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, or_, select

from ..models import AuditLog
from ..security import AuthContext, require_admin
from ..utils import iso_utc, tail_lines, utcnow
from .common import get_services, media_response, page_params, parse_date

router = APIRouter(tags=["logs"])

# application.log, application.txt and rotated backups such as app.log.1 .. app.log.9
_LOG_NAME_RE = re.compile(r"^[^\\/:*?\"<>|]+\.(?:log|txt)(?:\.\d+)?$", re.IGNORECASE)


def _is_log_name(name: str) -> bool:
    return bool(_LOG_NAME_RE.match(name))


def _allowed_logs(logs_dir: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        candidates = sorted(logs_dir.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return items
    for path in candidates:
        if not path.is_file() or not _is_log_name(path.name):
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        items.append(
            {
                "name": path.name,
                "size": stat.st_size,
                "modified_at": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
            }
        )
    return items


def _log_path(logs_dir: Path, name: str) -> Path:
    if not _is_log_name(name) or Path(name).name != name:
        raise HTTPException(status_code=400, detail="Invalid log file")
    root = logs_dir.resolve()
    candidate = (root / name).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid log file")
    if candidate.parent != root or not candidate.is_file():
        raise HTTPException(status_code=404, detail="Log file not found")
    return candidate


@router.get("/api/logs/files")
def log_files(request: Request, _user: AuthContext = Depends(require_admin)) -> dict[str, Any]:
    services = get_services(request)
    return {"items": _allowed_logs(services.paths.logs_dir)}


@router.get("/api/logs")
def read_log(
    request: Request,
    file: str = "app.log",
    lines: int = 300,
    _user: AuthContext = Depends(require_admin),
) -> dict[str, Any]:
    services = get_services(request)
    path = _log_path(services.paths.logs_dir, file)
    count = max(1, min(2000, int(lines)))
    content = tail_lines(path, count)
    return {
        "file": path.name,
        "lines": content,
        "count": len(content),
        "files": _allowed_logs(services.paths.logs_dir),
        "server_time": iso_utc(utcnow()),
    }


@router.get("/api/logs/download")
def download_log(
    request: Request, file: str = "app.log", _user: AuthContext = Depends(require_admin)
):
    services = get_services(request)
    path = _log_path(services.paths.logs_dir, file)
    return media_response(path, download=True, filename=path.name)


@router.get("/api/audit")
def read_audit(
    request: Request,
    page: int = 1,
    page_size: int = 50,
    q: str = "",
    action: str = "",
    date_from: str = "",
    date_to: str = "",
    _user: AuthContext = Depends(require_admin),
) -> dict[str, Any]:
    services = get_services(request)
    page, page_size = page_params(page, page_size)
    stmt = select(AuditLog)
    if q.strip():
        needle = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                AuditLog.username.ilike(needle),
                AuditLog.ip.ilike(needle),
                AuditLog.detail.ilike(needle),
            )
        )
    if action.strip():
        stmt = stmt.where(AuditLog.action == action.strip())
    start = parse_date(date_from)
    end = parse_date(date_to, end_of_day=True)
    if start:
        stmt = stmt.where(AuditLog.at >= start)
    if end:
        stmt = stmt.where(AuditLog.at <= end)
    with services.db.session() as db:
        total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        rows = db.scalars(
            stmt.order_by(AuditLog.at.desc()).offset((page - 1) * page_size).limit(page_size)
        ).all()
        actions = [
            row[0]
            for row in db.execute(
                select(AuditLog.action).distinct().order_by(AuditLog.action)
            ).all()
            if row[0]
        ]
        items = [
            {
                "id": row.id,
                "at": iso_utc(row.at),
                "username": row.username,
                "ip": row.ip,
                "action": row.action,
                "detail": row.detail,
            }
            for row in rows
        ]
    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "pages": max(1, (total + page_size - 1) // page_size),
        "actions": actions,
    }

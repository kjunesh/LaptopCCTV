"""Shared helpers for API routers."""

from __future__ import annotations

import mimetypes
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse

from ..config import AppPaths
from ..database import audit
from ..models import MotionEvent, Recording, User
from ..security import AuthContext
from ..state import AppServices
from ..utils import format_bytes, format_duration, iso_utc


def get_services(request: Request) -> AppServices:
    return request.app.state.services


def audit_action(request: Request, action: str, detail: str = "", username: str = "") -> None:
    services = get_services(request)
    auth: Optional[AuthContext] = getattr(request.state, "auth", None)
    try:
        with services.db.session() as db:
            audit(
                db,
                action,
                user=auth if auth else None,
                username=username,
                ip=services.security.client_ip(request),
                detail=detail,
            )
    except Exception:
        # Auditing must never break the request path.
        pass


def resolve_data_file(paths: AppPaths, relative: Optional[str]) -> Optional[Path]:
    if not relative:
        return None
    candidate = (paths.data_dir / relative).resolve()
    try:
        candidate.relative_to(paths.data_dir.resolve())
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def recording_dict(row: Recording, paths: AppPaths) -> dict[str, Any]:
    video = resolve_data_file(paths, row.path)
    thumbnail = resolve_data_file(paths, row.thumbnail_path)
    filename = Path(row.path).name if row.path else ""
    return {
        "id": row.id,
        "started_at": iso_utc(row.started_at),
        "ended_at": iso_utc(row.ended_at),
        "mode": row.mode,
        "status": row.status,
        "camera_name": row.camera_name,
        "duration_s": round(row.duration_s or 0.0, 1),
        "duration_human": format_duration(row.duration_s),
        "size_bytes": int(row.size_bytes or 0),
        "size_human": format_bytes(row.size_bytes or 0),
        "has_audio": bool(row.has_audio),
        "file": filename,
        "path": row.path,
        "available": bool(video),
        "thumbnail_url": f"/api/recordings/{row.id}/thumbnail" if thumbnail else None,
        "file_url": f"/api/recordings/{row.id}/file" if video else None,
        "download_url": f"/api/recordings/{row.id}/download" if video else None,
        "error": row.error,
    }


def event_dict(row: MotionEvent, paths: AppPaths) -> dict[str, Any]:
    snapshot = resolve_data_file(paths, row.snapshot_path)
    return {
        "id": row.id,
        "occurred_at": iso_utc(row.occurred_at),
        "ended_at": iso_utc(row.ended_at),
        "area_percent": round(row.area_percent or 0.0, 2),
        "camera_name": row.camera_name,
        "alert_sent": bool(row.alert_sent),
        "recording_id": row.recording_id,
        "snapshot_url": f"/api/events/{row.id}/snapshot" if snapshot else None,
        "details": row.details,
    }


def user_dict(row: User) -> dict[str, Any]:
    return {
        "id": row.id,
        "username": row.username,
        "role": row.role,
        "is_active": bool(row.is_active),
        "created_at": iso_utc(row.created_at),
        "last_login_at": iso_utc(row.last_login_at),
        "password_changed_at": iso_utc(row.password_changed_at),
    }


def media_response(
    path: Path,
    *,
    download: bool = False,
    filename: Optional[str] = None,
    max_age: int = 0,
) -> FileResponse:
    name = filename or path.name
    media_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
    disposition = "attachment" if download else "inline"
    return FileResponse(
        path,
        media_type=media_type,
        filename=name,
        content_disposition_type=disposition,
        headers={
            "Cache-Control": "private, no-store" if max_age == 0 else f"private, max-age={max_age}",
            "Accept-Ranges": "bytes",
            "X-Content-Type-Options": "nosniff",
        },
    )


def require_file(paths: AppPaths, relative: Optional[str], what: str = "File") -> Path:
    resolved = resolve_data_file(paths, relative)
    if resolved is None:
        raise HTTPException(status_code=404, detail=f"{what} not found")
    return resolved


def parse_date(value: Optional[str], end_of_day: bool = False) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid date: {value}") from exc
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    if end_of_day and len(value.strip()) <= 10:
        parsed = parsed.replace(hour=23, minute=59, second=59, microsecond=999999)
    return parsed


def page_params(page: int, page_size: int) -> tuple[int, int]:
    return max(1, int(page)), max(1, min(100, int(page_size)))

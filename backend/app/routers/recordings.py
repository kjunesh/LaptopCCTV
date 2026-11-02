"""Recording library API: list, stream, download, delete and storage summary."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, or_, select

from ..models import MotionEvent, Recording
from ..security import AuthContext, get_current_user, require_admin_csrf
from ..utils import format_bytes, utcnow
from .common import (
    audit_action,
    get_services,
    media_response,
    page_params,
    parse_date,
    recording_dict,
    require_file,
    resolve_data_file,
)

LOG = logging.getLogger("laptopcctv.api.recordings")
router = APIRouter(tags=["recordings"])


@router.get("/api/recordings")
def list_recordings(
    request: Request,
    page: int = 1,
    page_size: int = 24,
    mode: str = "",
    status: str = "",
    camera: str = "",
    q: str = "",
    date_from: str = "",
    date_to: str = "",
    _user: AuthContext = Depends(get_current_user),
) -> dict[str, Any]:
    services = get_services(request)
    page, page_size = page_params(page, page_size)
    stmt = select(Recording)
    if mode in {"motion", "continuous"}:
        stmt = stmt.where(Recording.mode == mode)
    if status in {"recording", "processing", "ready", "failed"}:
        stmt = stmt.where(Recording.status == status)
    if camera:
        stmt = stmt.where(Recording.camera_name == camera)
    if q.strip():
        needle = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Recording.path.ilike(needle),
                Recording.camera_name.ilike(needle),
            )
        )
    start = parse_date(date_from)
    end = parse_date(date_to, end_of_day=True)
    if start:
        stmt = stmt.where(Recording.started_at >= start)
    if end:
        stmt = stmt.where(Recording.started_at <= end)

    with services.db.session() as db:
        total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        rows = db.scalars(
            stmt.order_by(Recording.started_at.desc()).offset((page - 1) * page_size).limit(page_size)
        ).all()
        all_count = int(db.scalar(select(func.count(Recording.id))) or 0)
        total_bytes = int(db.scalar(select(func.coalesce(func.sum(Recording.size_bytes), 0))) or 0)
        ready_count = int(
            db.scalar(select(func.count(Recording.id)).where(Recording.status == "ready")) or 0
        )
        cameras = [
            row[0]
            for row in db.execute(
                select(Recording.camera_name).distinct().order_by(Recording.camera_name)
            ).all()
            if row[0]
        ]

    disk = services.system.disk()
    cfg = services.settings.get().recording
    return {
        "items": [recording_dict(row, services.paths) for row in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "pages": max(1, (total + page_size - 1) // page_size),
        "cameras": cameras,
        "summary": {
            "count": all_count,
            "ready": ready_count,
            "bytes": total_bytes,
            "bytes_human": format_bytes(total_bytes),
            "disk_free": disk["free"],
            "disk_free_human": disk["free_human"],
            "disk_percent": disk["percent"],
            "max_storage_gb": cfg.max_storage_gb,
            "retention_days": cfg.retention_days,
            "directory": cfg.directory or "recordings",
        },
        "recorder": services.recorder.status(),
    }


@router.get("/api/recordings/summary")
def recordings_summary(
    request: Request, _user: AuthContext = Depends(get_current_user)
) -> dict[str, Any]:
    return list_recordings(request, page=1, page_size=1, _user=_user)["summary"]


@router.get("/api/recordings/{recording_id}")
def get_recording(
    recording_id: int, request: Request, _user: AuthContext = Depends(get_current_user)
) -> dict[str, Any]:
    services = get_services(request)
    with services.db.session() as db:
        row = db.get(Recording, recording_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Recording not found")
        events = db.scalars(
            select(MotionEvent).where(MotionEvent.recording_id == recording_id)
        ).all()
        payload = recording_dict(row, services.paths)
        payload["events"] = [
            {"id": event.id, "occurred_at": event.occurred_at.isoformat() + "Z", "area_percent": event.area_percent}
            for event in events
        ]
    return payload


@router.get("/api/recordings/{recording_id}/thumbnail")
def recording_thumbnail(
    recording_id: int, request: Request, _user: AuthContext = Depends(get_current_user)
):
    services = get_services(request)
    with services.db.session() as db:
        row = db.get(Recording, recording_id)
        if row is None or not row.thumbnail_path:
            raise HTTPException(status_code=404, detail="Thumbnail not found")
        relative = row.thumbnail_path
    path = require_file(services.paths, relative, "Thumbnail")
    return media_response(path, max_age=300)


@router.get("/api/recordings/{recording_id}/file")
def recording_file(
    recording_id: int, request: Request, _user: AuthContext = Depends(get_current_user)
):
    services = get_services(request)
    with services.db.session() as db:
        row = db.get(Recording, recording_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Recording not found")
        if row.status != "ready":
            raise HTTPException(status_code=409, detail=f"Recording is not ready ({row.status})")
        relative = row.path
        filename = Path(row.path).name
    path = require_file(services.paths, relative, "Recording")
    return media_response(path, download=False, filename=filename)


@router.get("/api/recordings/{recording_id}/download")
def download_recording(
    recording_id: int, request: Request, _user: AuthContext = Depends(get_current_user)
):
    services = get_services(request)
    with services.db.session() as db:
        row = db.get(Recording, recording_id)
        if row is None or not row.path:
            raise HTTPException(status_code=404, detail="Recording not found")
    path = require_file(services.paths, row.path, "Recording")
    return media_response(path, download=True, filename=Path(row.path).name)


@router.delete("/api/recordings/{recording_id}")
def delete_recording(
    recording_id: int, request: Request, _auth: AuthContext = Depends(require_admin_csrf)
) -> dict[str, Any]:
    services = get_services(request)
    active = services.recorder.status()
    if active.get("active") and active.get("recording_id") == recording_id:
        raise HTTPException(status_code=409, detail="Cannot delete a recording that is still being written")
    with services.db.session() as db:
        row = db.get(Recording, recording_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Recording not found")
        if row.status in {"recording", "processing"}:
            raise HTTPException(status_code=409, detail="Recording is still being processed")
        video = resolve_data_file(services.paths, row.path)
        thumbnail = resolve_data_file(services.paths, row.thumbnail_path)
        stem = Path(row.path).name if row.path else f"recording {recording_id}"
        db.delete(row)
        db.flush()
    removed = 0
    for path in (video, thumbnail):
        if path is not None and path.exists():
            try:
                path.unlink()
                removed += 1
            except OSError:
                LOG.warning("Could not delete %s", path)
    audit_action(request, "recording.deleted", f"Deleted {stem}")
    return {"ok": True, "deleted_files": removed}


@router.post("/api/recordings/delete")
def bulk_delete_recordings(
    request: Request,
    payload: dict[str, Any],
    _auth: AuthContext = Depends(require_admin_csrf),
) -> dict[str, Any]:
    services = get_services(request)
    ids = payload.get("ids", [])
    if not isinstance(ids, list):
        raise HTTPException(status_code=400, detail="ids must be an array")
    clean_ids: list[int] = []
    for value in ids[:200]:
        try:
            clean_ids.append(int(value))
        except (TypeError, ValueError):
            continue
    deleted = 0
    with services.db.session() as db:
        rows = db.scalars(select(Recording).where(Recording.id.in_(clean_ids))).all()
        for row in rows:
            if row.status in {"recording", "processing"}:
                continue
            for relative in (row.path, row.thumbnail_path):
                path = resolve_data_file(services.paths, relative)
                if path is not None:
                    try:
                        path.unlink()
                    except OSError:
                        pass
            db.delete(row)
            deleted += 1
    audit_action(request, "recording.bulk_deleted", f"Deleted {deleted} recordings")
    return {"ok": True, "deleted": deleted}

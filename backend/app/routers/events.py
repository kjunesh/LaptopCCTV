"""Motion event API: timeline, snapshots and cleanup."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select

from ..models import MotionEvent, Recording
from ..security import AuthContext, get_current_user, require_admin_csrf
from ..utils import utcnow
from .common import (
    audit_action,
    event_dict,
    get_services,
    page_params,
    parse_date,
    recording_dict,
    resolve_data_file,
    require_file,
    media_response,
)

LOG = logging.getLogger("laptopcctv.api.events")
router = APIRouter(tags=["events"])


@router.get("/api/events")
def list_events(
    request: Request,
    page: int = 1,
    page_size: int = 24,
    camera: str = "",
    alerted: str = "",
    date_from: str = "",
    date_to: str = "",
    _user: AuthContext = Depends(get_current_user),
) -> dict[str, Any]:
    services = get_services(request)
    page, page_size = page_params(page, page_size)
    stmt = select(MotionEvent)
    if camera:
        stmt = stmt.where(MotionEvent.camera_name == camera)
    if alerted in {"yes", "no"}:
        stmt = stmt.where(MotionEvent.alert_sent.is_(alerted == "yes"))
    start = parse_date(date_from)
    end = parse_date(date_to, end_of_day=True)
    if start:
        stmt = stmt.where(MotionEvent.occurred_at >= start)
    if end:
        stmt = stmt.where(MotionEvent.occurred_at <= end)

    with services.db.session() as db:
        total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        rows = db.scalars(
            stmt.order_by(MotionEvent.occurred_at.desc()).offset((page - 1) * page_size).limit(page_size)
        ).all()
        today_start = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        today_count = int(
            db.scalar(
                select(func.count(MotionEvent.id)).where(MotionEvent.occurred_at >= today_start)
            )
            or 0
        )
        alerted_count = int(
            db.scalar(
                select(func.count(MotionEvent.id)).where(MotionEvent.alert_sent.is_(True))
            )
            or 0
        )
        cameras = [
            row[0]
            for row in db.execute(
                select(MotionEvent.camera_name).distinct().order_by(MotionEvent.camera_name)
            ).all()
            if row[0]
        ]
        items = [event_dict(row, services.paths) for row in rows]
    cameras = services.multi_cam.list_cameras()
    primary_motion = {}
    for cam in cameras:
        status = services.multi_cam.get_camera_status(cam.id)
        if status and status.get("motion"):
            primary_motion = status["motion"]
            break
    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "pages": max(1, (total + page_size - 1) // page_size),
        "cameras": cameras,
        "summary": {"total": total, "today": today_count, "alerted": alerted_count},
        "motion": primary_motion,
    }


@router.get("/api/events/{event_id}")
def get_event(
    event_id: int, request: Request, _user: AuthContext = Depends(get_current_user)
) -> dict[str, Any]:
    services = get_services(request)
    with services.db.session() as db:
        row = db.get(MotionEvent, event_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Motion event not found")
        payload = event_dict(row, services.paths)
        if row.recording_id:
            recording = db.get(Recording, row.recording_id)
            if recording is not None:
                payload["recording"] = recording_dict(recording, services.paths)
    return payload


@router.get("/api/events/{event_id}/snapshot")
def event_snapshot(
    event_id: int, request: Request, _user: AuthContext = Depends(get_current_user)
):
    services = get_services(request)
    with services.db.session() as db:
        row = db.get(MotionEvent, event_id)
        if row is None or not row.snapshot_path:
            raise HTTPException(status_code=404, detail="Snapshot not found")
        relative = row.snapshot_path
    path = require_file(services.paths, relative, "Snapshot")
    return media_response(path, download=False, filename=path.name, max_age=300)


@router.get("/api/events/{event_id}/snapshot/download")
def download_event_snapshot(
    event_id: int, request: Request, _user: AuthContext = Depends(get_current_user)
):
    services = get_services(request)
    with services.db.session() as db:
        row = db.get(MotionEvent, event_id)
        if row is None or not row.snapshot_path:
            raise HTTPException(status_code=404, detail="Snapshot not found")
        relative = row.snapshot_path
    path = require_file(services.paths, relative, "Snapshot")
    return media_response(path, download=True, filename=path.name)


@router.delete("/api/events/{event_id}")
def delete_event(
    event_id: int, request: Request, _auth: AuthContext = Depends(require_admin_csrf)
) -> dict[str, Any]:
    services = get_services(request)
    with services.db.session() as db:
        row = db.get(MotionEvent, event_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Motion event not found")
        snapshot = resolve_data_file(services.paths, row.snapshot_path)
        db.delete(row)
    if snapshot is not None:
        try:
            snapshot.unlink(missing_ok=True)
        except OSError:
            LOG.warning("Could not delete event snapshot %s", snapshot)
    audit_action(request, "event.deleted", f"Deleted motion event {event_id}")
    return {"ok": True}


@router.post("/api/events/delete")
def bulk_delete_events(
    request: Request,
    payload: dict[str, Any],
    _auth: AuthContext = Depends(require_admin_csrf),
) -> dict[str, Any]:
    services = get_services(request)
    ids = payload.get("ids", [])
    if not isinstance(ids, list):
        raise HTTPException(status_code=400, detail="ids must be an array")
    clean_ids: list[int] = []
    for value in ids[:500]:
        try:
            clean_ids.append(int(value))
        except (TypeError, ValueError):
            continue
    deleted = 0
    with services.db.session() as db:
        rows = db.scalars(select(MotionEvent).where(MotionEvent.id.in_(clean_ids))).all()
        for row in rows:
            snapshot = resolve_data_file(services.paths, row.snapshot_path)
            if snapshot is not None:
                try:
                    snapshot.unlink(missing_ok=True)
                except OSError:
                    pass
            db.delete(row)
            deleted += 1
    audit_action(request, "event.bulk_deleted", f"Deleted {deleted} motion events")
    return {"ok": True, "deleted": deleted}

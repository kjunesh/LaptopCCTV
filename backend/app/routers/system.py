"""System information, network helpers and maintenance endpoints."""

from __future__ import annotations

import logging
import os
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import func, select

from ..models import MotionEvent, Recording
from ..security import AuthContext, get_current_user, require_admin, require_admin_csrf
from ..utils import format_bytes, format_duration, iso_utc, utcnow
from .common import audit_action, get_services

LOG = logging.getLogger("laptopcctv.api.system")
router = APIRouter(tags=["system"])


def _recording_totals(services) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    with services.db.session() as db:
        count = int(db.scalar(select(func.count(Recording.id))) or 0)
        ready = int(
            db.scalar(select(func.count(Recording.id)).where(Recording.status == "ready")) or 0
        )
        total_bytes = int(
            db.scalar(select(func.coalesce(func.sum(Recording.size_bytes), 0))) or 0
        )
        events = int(db.scalar(select(func.count(MotionEvent.id))) or 0)
        events_today = int(
            db.scalar(
                select(func.count(MotionEvent.id)).where(
                    MotionEvent.occurred_at
                    >= utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
                )
            )
            or 0
        )
    return {
        "count": count,
        "ready": ready,
        "bytes": total_bytes,
        "bytes_human": format_bytes(total_bytes),
        "events": events,
        "events_today": events_today,
    }


@router.get("/api/status")
def status(request: Request, _user: AuthContext = Depends(get_current_user)) -> dict[str, Any]:
    services = get_services(request)
    camera = services.camera.status()
    cameras = services.camera_statuses()
    audio = services.audio.status()
    recorder = services.recorder.status()
    hub = services.hub.status()
    retention = services.retention.status()
    disk = services.system.disk()
    totals = _recording_totals(services)
    alerts = services.alerts.status()
    network = services.system.network_info()
    return {
        "ok": True,
        "version": services.version,
        "uptime_s": int(services.uptime_seconds),
        "uptime_human": format_duration(services.uptime_seconds),
        "server_time": iso_utc(utcnow()),
        "server_mono": time.monotonic(),
        "camera": camera,
        "cameras": cameras,
        "audio": audio,
        "recording": recorder,
        "hub": hub,
        "retention": retention,
        "alerts": alerts,
        "disk": disk,
        "recordings": totals,
        "network": {
            "lan_url": network.get("lan_url"),
            "public_ip": network.get("public_ip", {}).get("ip"),
            "public_url": services.startup.public_url,
            "tls": services.startup.tls.enabled,
        },
        "environment": "service" if os.getenv("LAPTOP_CCTV_SERVICE") == "1" else "console",
    }


@router.get("/api/system/info")
def system_info(
    request: Request,
    refresh: int = 0,
    _user: AuthContext = Depends(require_admin),
) -> dict[str, Any]:
    services = get_services(request)
    info = services.system.snapshot(refresh_public_ip=bool(refresh))
    info["camera"] = services.camera.status()
    info["cameras"] = services.camera_statuses()
    info["audio"] = services.audio.status()
    info["recording"] = services.recorder.status()
    info["retention"] = services.retention.status()
    info["hub"] = services.hub.status()
    info["alerts"] = services.alerts.status()
    info["ddns"] = services.ddns.status()
    info["recordings"] = _recording_totals(services)
    secondary = next(
        (status for status in info["cameras"] if status.get("camera_id") == "secondary"), None
    )
    info["health"] = {
        "database": services.db.check(),
        "camera_online": bool(info["camera"].get("online")),
        "secondary_camera_enabled": bool(secondary and secondary.get("enabled")),
        "secondary_camera_online": bool(secondary and secondary.get("online")),
        "audio_capturing": bool(info["audio"].get("capturing")),
        "recording_active": bool(info["recording"].get("active")),
        "viewers": info["hub"].get("viewers", 0),
        "server_time": iso_utc(utcnow()),
        "uptime_human": format_duration(services.uptime_seconds),
    }
    return info


@router.get("/api/system/qr.svg")
def system_qr(
    request: Request,
    target: str = "lan",
    _user: AuthContext = Depends(require_admin),
) -> Response:
    services = get_services(request)
    network = services.system.network_info()
    if target == "local":
        url = network["local_url"]
    elif target == "public":
        url = network.get("public_url") or network["lan_url"]
    else:
        url = network.get("lan_url") or network["local_url"]
    try:
        svg = services.system.qr_svg(url)
    except Exception as exc:
        LOG.exception("QR code generation failed")
        raise HTTPException(status_code=500, detail=f"Could not generate QR code: {exc}") from exc
    return Response(
        svg,
        media_type="image/svg+xml",
        headers={"Cache-Control": "no-store", "X-QR-Target": url},
    )


@router.get("/api/system/network")
def system_network(
    request: Request,
    refresh: int = 0,
    _user: AuthContext = Depends(require_admin),
) -> dict[str, Any]:
    services = get_services(request)
    return {
        "network": services.system.network_info(refresh=bool(refresh)),
        "ddns": services.ddns.status(),
    }


@router.get("/api/system/updates")
def system_updates(
    request: Request,
    refresh: int = 0,
    _user: AuthContext = Depends(require_admin),
) -> dict[str, Any]:
    services = get_services(request)
    return services.updates.check(force=bool(refresh))


@router.post("/api/system/cleanup")
async def run_cleanup(
    request: Request, _user: AuthContext = Depends(require_admin_csrf)
) -> dict[str, Any]:
    from starlette.concurrency import run_in_threadpool

    services = get_services(request)
    result = await run_in_threadpool(services.retention.cleanup)
    audit_action(
        request,
        "maintenance.cleanup",
        f"Deleted {result.get('deleted_recordings', 0)} recordings, {result.get('deleted_events', 0)} events",
    )
    return {"ok": True, "result": result}

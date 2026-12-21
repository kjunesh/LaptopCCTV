"""Runtime settings, camera controls and configuration tests."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from ..audio import AudioManager
from ..camera_devices import enumerate_camera_devices
from ..security import AuthContext, require_admin, require_admin_csrf
from ..utils import find_ffmpeg
from .common import audit_action, get_services

LOG = logging.getLogger("laptopcctv.api.settings")
router = APIRouter(tags=["settings"])


def _validation_detail(exc: ValidationError) -> str:
    messages: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ()) if part != "body")
        message = str(error.get("msg", "invalid value")).replace("Value error, ", "")
        messages.append(f"{location or 'settings'}: {message}")
    return "; ".join(messages) or "Invalid settings"


@router.get("/api/settings")
def get_settings(
    request: Request, _user: AuthContext = Depends(require_admin)
) -> dict[str, Any]:
    services = get_services(request)
    data = services.settings.public_dict()
    startup = services.startup
    data["startup"] = {
        "host": startup.host,
        "port": startup.port,
        "tls_enabled": startup.tls.enabled,
        "certfile": startup.tls.certfile,
        "keyfile": startup.tls.keyfile,
        "public_url": startup.public_url,
        "trust_proxy": startup.trust_proxy,
        "allowed_hosts": startup.allowed_hosts,
        "config_path": str(services.paths.startup_config),
        "data_dir": str(services.paths.data_dir),
    }
    data["status"] = {
        "camera": services.camera_statuses()[0] if services.camera_statuses() else {},
        "cameras": services.camera_statuses(),
        "audio": services.audio.status(),
        "ffmpeg": find_ffmpeg() or "",
        "audio_devices": AudioManager.list_devices(),
    }
    data["options"] = {
        "camera_backends": ["auto", "dshow", "msmf", "any"],
        "resolutions": [
            {"label": "640 x 480 (VGA)", "width": 640, "height": 480},
            {"label": "1280 x 720 (HD)", "width": 1280, "height": 720},
            {"label": "1920 x 1080 (Full HD)", "width": 1920, "height": 1080},
            {"label": "2560 x 1440 (QHD)", "width": 2560, "height": 1440},
        ],
        "recording_modes": ["off", "motion", "continuous"],
        "ddns_providers": ["duckdns", "noip", "custom"],
        "smtp_security": ["starttls", "ssl", "none"],
    }
    return data


@router.put("/api/settings")
def update_settings(
    request: Request,
    payload: dict[str, Any] = Body(...),
    _user: AuthContext = Depends(require_admin_csrf),
) -> dict[str, Any]:
    services = get_services(request)
    try:
        services.settings.update(payload)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=_validation_detail(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        LOG.exception("Failed to update settings")
        raise HTTPException(status_code=500, detail=f"Could not save settings: {exc}") from exc
    # A manual recording-mode choice wins over the guard timer's runtime
    # override; otherwise the timer would force it back within a minute.
    recording = payload.get("recording")
    if isinstance(recording, dict) and "mode" in recording:
        clear_mode = getattr(services.recorder, "clear_mode", None)
        if callable(clear_mode):
            clear_mode()
    changed = sorted(key for key in payload.keys() if key not in {"clear_secrets"})
    audit_action(request, "settings.updated", f"Changed sections: {', '.join(changed) or 'none'}")
    result = services.settings.public_dict()
    result["ok"] = True
    return result


@router.get("/api/camera/devices")
def camera_devices(
    request: Request,
    backend: str = "auto",
    _user: AuthContext = Depends(require_admin),
) -> dict[str, Any]:
    """List connected cameras and the indices OpenCV will use."""

    services = get_services(request)
    settings = services.settings.get()
    preferred = (backend or "auto").strip().lower()
    if preferred not in {"auto", "dshow", "msmf", "any"}:
        raise HTTPException(status_code=400, detail="backend must be auto, dshow, msmf or any")
    if preferred == "auto":
        primary = settings.cameras.get("primary")
        if primary is None and settings.cameras:
            primary = next(iter(settings.cameras.values()))
        preferred = primary.backend if primary and primary.backend in {"dshow", "msmf"} else "dshow"
    devices, error = enumerate_camera_devices(preferred)
    statuses = services.camera_statuses()
    active_sources = {
        status.get("camera_id"): status.get("source_active")
        for status in statuses
        if status.get("camera_id")
    }
    infos = services.multi_cam.list_cameras()
    configured = {cam.id: cam.source for cam in infos}
    enabled = {cam.id: cam.enabled for cam in infos}
    active = {cam_id: active_sources.get(cam_id) for cam_id in active_sources}
    return {
        "ok": not error,
        "backend": preferred,
        "devices": [device.as_dict() for device in devices],
        "error": error,
        "configured": {
            "cameras": configured,
            "primary": configured.get("primary", ""),
            "secondary": configured.get("secondary", ""),
        },
        "enabled": {
            "cameras": enabled,
            "primary": enabled.get("primary", False),
            "secondary": enabled.get("secondary", False),
        },
        "active": {
            "cameras": active,
            "primary": active.get("primary"),
            "secondary": active.get("secondary"),
        },
    }


@router.post("/api/camera/onvif/discover")
def onvif_discover(
    request: Request,
    payload: dict[str, Any] = Body(default={}),
    _user: AuthContext = Depends(require_admin_csrf),
) -> dict[str, Any]:
    """Find ONVIF cameras on the LAN with WS-Discovery."""

    services = get_services(request)
    timeout = max(1.0, min(15.0, float(payload.get("timeout") or 4)))
    devices = services.multi_cam.discover_onvif_cameras(timeout=timeout)
    return {
        "ok": True,
        "devices": [
            {
                "address": device.address,
                "port": device.port,
                "xaddr": device.xaddr,
                "name": device.name,
                "manufacturer": device.manufacturer,
                "model": device.model,
            }
            for device in devices
        ],
    }


@router.post("/api/camera/onvif/probe")
def onvif_probe(
    payload: dict[str, Any] = Body(...),
    _user: AuthContext = Depends(require_admin_csrf),
) -> dict[str, Any]:
    """Read an ONVIF device's media profiles and resolve their RTSP URIs."""

    from ..onvif import probe

    try:
        device = probe(
            xaddr=str(payload.get("xaddr") or ""),
            host=str(payload.get("host") or ""),
            port=int(payload.get("port") or 0),
            scheme=str(payload.get("scheme") or "http"),
            username=str(payload.get("username") or ""),
            password=str(payload.get("password") or ""),
            timeout=max(1.0, min(20.0, float(payload.get("timeout") or 6))),
            insecure=bool(payload.get("insecure")),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"ok": True, "device": device.to_dict()}


@router.post("/api/camera/restart")
def restart_camera(
    request: Request,
    camera: str = "all",
    _user: AuthContext = Depends(require_admin_csrf),
) -> dict[str, Any]:
    services = get_services(request)
    target = (camera or "all").strip().lower()

    restarted: list[str] = []
    if target == "all":
        for cam_id in [cam.id for cam in services.multi_cam.list_cameras()]:
            if services.multi_cam.restart_camera(cam_id):
                restarted.append(cam_id)
    else:
        if services.multi_cam.restart_camera(target):
            restarted.append(target)
        else:
            raise HTTPException(status_code=404, detail=f"Camera {target} not found")

    audit_action(
        request,
        "camera.restart",
        f"Camera pipeline restarted by administrator ({', '.join(restarted) or 'none'})",
    )
    return {
        "ok": True,
        "message": f"Restart requested for {', '.join(restarted) or 'no cameras'}",
        "restarted": restarted,
    }


@router.post("/api/settings/test-alert")
async def test_alert(
    request: Request,
    payload: dict[str, Any] = Body(...),
    _user: AuthContext = Depends(require_admin_csrf),
) -> dict[str, Any]:
    services = get_services(request)
    channel = str(payload.get("channel", "")).strip()
    if channel not in {"telegram", "email", "whatsapp"}:
        raise HTTPException(status_code=400, detail="channel must be 'telegram', 'email' or 'whatsapp'")
    ok, detail = await run_in_threadpool(services.alerts.send_test, channel)
    audit_action(request, "alert.test", f"{channel}: {'success' if ok else 'failure'}")
    return {"ok": ok, "channel": channel, "message": detail}


@router.post("/api/ddns/update")
async def ddns_update(
    request: Request, _user: AuthContext = Depends(require_admin_csrf)
) -> dict[str, Any]:
    services = get_services(request)
    ok, detail = await run_in_threadpool(services.ddns.update_now, True)
    audit_action(request, "ddns.update", f"{'success' if ok else 'failure'}: {detail[:200]}")
    return {"ok": ok, "message": detail, "status": services.ddns.status()}

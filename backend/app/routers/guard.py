"""Dashboard proxy for Lycan's local guard control API.

The browser talks to LaptopCCTV on its own origin; this router forwards to the
guard's loopback-only HTTP server, so no CORS or extra credentials are exposed.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..security import get_current_user, require_admin, require_admin_csrf
from .common import get_services

router = APIRouter(tags=["guard"])

GUARD_API = "http://127.0.0.1:8090"


def _request(path: str, body: dict[str, Any] | None = None, timeout: int = 12) -> Any:
    url = GUARD_API + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data else {}
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=f"Lycan guard is unreachable: {exc}") from exc


@router.get("/api/guard/status")
def guard_status(_user: Any = Depends(get_current_user)) -> Any:
    return _request("/status")


@router.get("/api/guard/log")
def guard_log(tail: int = 50, _user: Any = Depends(get_current_user)) -> Any:
    return _request(f"/log?tail={max(1, min(tail, 500))}")


@router.get("/api/guard/system")
def guard_system(_user: Any = Depends(get_current_user)) -> Any:
    """Latest local-computer / system health snapshot from Lycan Guard."""
    return _request("/system", timeout=30)


@router.get("/api/guard/triggers")
def guard_triggers(_user: Any = Depends(get_current_user)) -> Any:
    return _request("/triggers")


@router.get("/api/guard/report")
def guard_report(_user: Any = Depends(get_current_user)) -> Any:
    return _request("/report", timeout=120)


@router.post("/api/guard/command")
def guard_command(payload: dict[str, Any], _admin: Any = Depends(require_admin_csrf)) -> Any:
    return _request("/command", payload)


@router.post("/api/guard/chat")
def guard_chat(payload: dict[str, Any], _user: Any = Depends(get_current_user)) -> Any:
    return _request("/chat", payload, timeout=180)


@router.post("/api/guard/enroll")
def guard_enroll(
    payload: dict[str, Any],
    _admin: Any = Depends(require_admin_csrf),
) -> Any:
    """Teach the guard a tracked subject from the selected camera's live frame."""
    return _request("/enroll", payload, timeout=60)


@router.post("/api/guard/identify")
def guard_identify(payload: dict[str, Any], _user: Any = Depends(get_current_user)) -> Any:
    """Ask the guard which enrolled subject is in the selected camera's frame."""
    return _request("/identify", payload, timeout=60)


@router.post("/api/guard/train")
def guard_train(payload: dict[str, Any], _admin: Any = Depends(require_admin_csrf)) -> Any:
    """Train a subject or an empty-room background from a curated JPEG."""
    return _request("/train", payload, timeout=30)


@router.post("/api/guard/subject")
def guard_subject(
    payload: dict[str, Any],
    _admin: Any = Depends(require_admin_csrf),
) -> Any:
    """Rename a tracked subject or change its camera and appearance."""
    return _request("/subject", payload, timeout=20)


@router.post("/api/guard/cameras")
def guard_cameras(
    payload: dict[str, Any],
    _admin: Any = Depends(require_admin_csrf),
) -> Any:
    """Change which cameras this guard instance watches."""
    return _request("/cameras", payload, timeout=20)


@router.post("/api/guard/alert")
def guard_external_alert(
    request: Request,
    payload: dict[str, Any],
    _admin: Any = Depends(require_admin),
) -> dict[str, Any]:
    """Send a guard alert through LaptopCCTV's configured Telegram/WhatsApp/Email."""
    message = str(payload.get("message") or "").strip()
    if not message:
        raise HTTPException(status_code=400, detail="message is required")
    services = get_services(request)
    data = {
        "message": message,
        "camera_name": str(payload.get("camera_name") or "Lycan Guard"),
        "occurred_at": payload.get("occurred_at"),
        "snapshot_path": payload.get("snapshot_path"),
        "snapshot_base64": payload.get("snapshot_base64"),
        "priority": payload.get("priority"),
        "category": payload.get("category"),
        "event_id": None,
    }
    services.alerts.handle_motion(data)
    return {"queued": True}

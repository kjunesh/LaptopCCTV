"""Dashboard proxy for Lycan's local guard control API.

The browser talks to LaptopCCTV on its own origin; this router forwards to the
guard's loopback-only HTTP server, so no CORS or extra credentials are exposed.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from ..security import get_current_user, require_admin_csrf

router = APIRouter(tags=["guard"])

GUARD_API = "http://127.0.0.1:8090"


def _request(path: str, body: dict[str, Any] | None = None) -> Any:
    url = GUARD_API + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data else {}
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(req, timeout=12) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=f"Lycan guard is unreachable: {exc}") from exc


@router.get("/api/guard/status")
def guard_status(_user: Any = Depends(get_current_user)) -> Any:
    return _request("/status")


@router.get("/api/guard/log")
def guard_log(tail: int = 50, _user: Any = Depends(get_current_user)) -> Any:
    return _request(f"/log?tail={max(1, min(tail, 500))}")


@router.get("/api/guard/triggers")
def guard_triggers(_user: Any = Depends(get_current_user)) -> Any:
    return _request("/triggers")


@router.post("/api/guard/command")
def guard_command(payload: dict[str, Any], _admin: Any = Depends(require_admin_csrf)) -> Any:
    return _request("/command", payload)


@router.post("/api/guard/chat")
def guard_chat(payload: dict[str, Any], _user: Any = Depends(get_current_user)) -> Any:
    return _request("/chat", payload)

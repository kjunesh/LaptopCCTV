"""Server-rendered pages and dashboard shell."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.templating import Jinja2Templates

from ..security import AuthContext
from ..state import AppServices

router = APIRouter()

NAV_ITEMS = [
    {"page": "dashboard", "path": "/dashboard", "label": "Live View", "icon": "bi-broadcast-pin"},
    {"page": "recordings", "path": "/recordings", "label": "Recordings", "icon": "bi-camera-replay"},
    {"page": "events", "path": "/events", "label": "Motion Events", "icon": "bi-activity"},
    {"page": "guard", "path": "/guard", "label": "Lycan Guard", "icon": "bi-shield-check"},
    {"page": "settings", "path": "/settings", "label": "Settings", "icon": "bi-sliders", "admin": True},
    {"page": "users", "path": "/users", "label": "Users", "icon": "bi-people", "admin": True},
    {"page": "logs", "path": "/logs", "label": "Logs", "icon": "bi-file-earmark-text", "admin": True},
    {"page": "system", "path": "/system", "label": "System", "icon": "bi-cpu", "admin": True},
]

PAGE_TITLES = {
    "dashboard": "Live View",
    "recordings": "Recordings",
    "events": "Motion Events",
    "guard": "Lycan Guard",
    "settings": "Settings",
    "users": "User Management",
    "logs": "Logs",
    "system": "System Information",
}


def _services(request: Request) -> AppServices:
    return request.app.state.services


def _templates(request: Request) -> Jinja2Templates:
    return request.app.state.templates


def _auth(request: Request) -> Optional[AuthContext]:
    return getattr(request.state, "auth", None)


def _login_redirect(request: Request) -> RedirectResponse:
    target = request.url.path
    if request.url.query:
        target += "?" + request.url.query
    return RedirectResponse(f"/login?next={target}", status_code=303)


def _render_page(request: Request, page: str) -> HTMLResponse:
    services = _services(request)
    auth = _auth(request)
    assert auth is not None
    items = [item for item in NAV_ITEMS if not item.get("admin") or auth.is_admin]
    return _templates(request).TemplateResponse(
        request,
        "app.html",
        {
            "page": page,
            "page_title": PAGE_TITLES.get(page, "Lycandrone Server"),
            "nav_items": items,
            "user": {"username": auth.username, "role": auth.role, "id": auth.user_id},
            "csrf_token": auth.csrf_token,
            "version": services.version,
            "setup_required": False,
            "public_url": services.startup.public_url,
        },
    )


@router.get("/", include_in_schema=False)
def index(request: Request) -> RedirectResponse:
    services = _services(request)
    if not services.security.has_users():
        return RedirectResponse("/setup", status_code=303)
    if _auth(request) is None:
        return RedirectResponse("/login", status_code=303)
    return RedirectResponse("/dashboard", status_code=303)


@router.get("/login", response_class=HTMLResponse, include_in_schema=False)
def login_page(request: Request):
    services = _services(request)
    if not services.security.has_users():
        return RedirectResponse("/setup", status_code=303)
    if _auth(request) is not None:
        return RedirectResponse("/dashboard", status_code=303)
    return _templates(request).TemplateResponse(
        request,
        "login.html",
        {
            "version": services.version,
            "error": "",
            "next": request.query_params.get("next", "/dashboard"),
        },
    )


@router.get("/setup", response_class=HTMLResponse, include_in_schema=False)
def setup_page(request: Request):
    services = _services(request)
    if services.security.has_users():
        return RedirectResponse("/login", status_code=303)
    token_file = str(services.paths.setup_token_file)
    return _templates(request).TemplateResponse(
        request,
        "setup-wizard.html",
        {
            "version": services.version,
            "token_path": token_file,
            "data_dir": str(services.paths.data_dir),
            "lan_url": services.system.network_info().get("lan_url", ""),
        },
    )


@router.get("/dashboard", response_class=HTMLResponse, include_in_schema=False)
def dashboard_page(request: Request):
    if _auth(request) is None:
        return _login_redirect(request)
    return _render_page(request, "dashboard")


@router.get("/recordings", response_class=HTMLResponse, include_in_schema=False)
def recordings_page(request: Request):
    if _auth(request) is None:
        return _login_redirect(request)
    return _render_page(request, "recordings")


@router.get("/events", response_class=HTMLResponse, include_in_schema=False)
def events_page(request: Request):
    if _auth(request) is None:
        return _login_redirect(request)
    return _render_page(request, "events")


@router.get("/guard", response_class=HTMLResponse, include_in_schema=False)
def guard_page(request: Request):
    if _auth(request) is None:
        return _login_redirect(request)
    return _render_page(request, "guard")


def _admin_page(request: Request, page: str):
    auth = _auth(request)
    if auth is None:
        return _login_redirect(request)
    if not auth.is_admin:
        return _templates(request).TemplateResponse(
            request,
            "error.html",
            {
                "version": _services(request).version,
                "status_code": 403,
                "title": "Administrator access required",
                "message": "This page is restricted to administrators.",
                "user": {"username": auth.username, "role": auth.role},
            },
            status_code=403,
        )
    return _render_page(request, page)


@router.get("/settings", response_class=HTMLResponse, include_in_schema=False)
def settings_page(request: Request):
    return _admin_page(request, "settings")


@router.get("/users", response_class=HTMLResponse, include_in_schema=False)
def users_page(request: Request):
    return _admin_page(request, "users")


@router.get("/logs", response_class=HTMLResponse, include_in_schema=False)
def logs_page(request: Request):
    return _admin_page(request, "logs")


@router.get("/system", response_class=HTMLResponse, include_in_schema=False)
def system_page(request: Request):
    return _admin_page(request, "system")


@router.get("/healthz", include_in_schema=False)
def healthz(request: Request) -> dict[str, Any]:
    services = _services(request)
    cameras = services.camera_statuses()
    cam_online = any(
        status.get("online") for status in cameras if status.get("enabled", True)
    )
    return {
        "status": "ok",
        "version": services.version,
        "uptime_s": int(services.uptime_seconds),
        "camera_online": cam_online,
    }

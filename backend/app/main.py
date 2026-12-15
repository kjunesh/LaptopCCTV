"""FastAPI application factory, lifespan wiring and security middleware."""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import AsyncIterator, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.templating import Jinja2Templates

from . import __app_name__, __version__
from .ai_detection import AIDetectionManager, download_yolo_model
from .alerts import AlertService
from .audio import AudioManager
from .cloud import CloudBackupManager, WebhookManager
from .config import (
    AppPaths,
    ConfigError,
    StartupConfig,
    clear_setup_token,
    is_https,
    load_startup_config,
)
from .database import Database
from .ddns import DdnsService
from .multicam import MultiCameraManager, SetupWizard
from .recording import RecorderPool
from .retention import RetentionService
from .routers import auth, events, guard, logs, pages, recordings, settings as settings_api, system, users, v3
from .scheduler import ActionRuleEngine, ScheduleManager
from .security import SecurityService, security_headers
from .settings_store import SettingsStore, default_settings
from .state import AppServices
from .streaming import LiveHub, router as streaming_router
from .system import SystemMonitor
from .updates import UpdateService
from .utils import format_duration, iso_utc, setup_logging, utcnow

LOG = logging.getLogger("laptopcctv.main")


def _frontend_dir(paths: AppPaths) -> Path:
    candidate = paths.root / "frontend"
    if not (candidate / "templates").is_dir():
        raise ConfigError(f"Frontend templates are missing under {candidate}")
    return candidate


def _http_error_response(request: Request, exc: HTTPException):
    if request.url.path.startswith("/api/") or "application/json" in request.headers.get("accept", ""):
        return JSONResponse(
            {"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers
        )
    templates: Optional[Jinja2Templates] = getattr(request.app.state, "templates", None)
    if templates is None:
        return PlainTextResponse(str(exc.detail), status_code=exc.status_code)
    user = getattr(request.state, "auth", None)
    return templates.TemplateResponse(
        request,
        "error.html",
        {
            "version": __version__,
            "status_code": exc.status_code,
            "title": {401: "Sign in required", 403: "Access denied", 404: "Page not found"}.get(
                exc.status_code, "Something went wrong"
            ),
            "message": exc.detail,
            "user": {"username": user.username, "role": user.role} if user else None,
        },
        status_code=exc.status_code,
        headers=exc.headers,
    )


def create_app(
    startup: Optional[StartupConfig] = None,
    paths: Optional[AppPaths] = None,
    config_path: Optional[Path] = None,
) -> FastAPI:
    if startup is None or paths is None:
        startup, paths = load_startup_config(config_path)
    setup_logging(paths, startup.log_level)
    frontend = _frontend_dir(paths)

    docs_enabled = os.getenv("LAPTOP_CCTV_DOCS", "").strip() in {"1", "true", "yes"}
    app = FastAPI(
        title=__app_name__,
        version=__version__,
        docs_url="/api/docs" if docs_enabled else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if docs_enabled else None,
    )
    app.state.startup_config = startup
    app.state.app_paths = paths
    app.state.templates = Jinja2Templates(directory=str(frontend / "templates"))
    app.state.templates.env.globals.update(
        app_name=__app_name__,
        version=__version__,
        year=utcnow().year,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        loop = asyncio.get_running_loop()
        LOG.info("Starting %s %s", __app_name__, __version__)
        db = Database(paths.database_url)
        db.create_schema()
        settings = SettingsStore(db)
        security = SecurityService(db, startup, paths, settings)
        if not security.has_users():
            security.setup_token()
            LOG.warning(
                "First-run setup is required. The setup token is stored in %s",
                paths.setup_token_file,
            )
        else:
            # A token left behind by an interrupted earlier setup (or an
            # upgrade) must not survive: setup is already complete, and a
            # stale token only produces confusing "invalid token" errors on
            # reinstall.  Removing it also lets the installer reliably tell
            # "/login" apart from "/setup".
            clear_setup_token(paths)
        system_monitor = SystemMonitor(startup, paths)
        alerts = AlertService(db, paths, startup, settings)
        audio = AudioManager(settings.get().audio)

        # Initialize MultiCameraManager (v3 multi-camera support)
        multi_cam = MultiCameraManager(settings, paths, alerts, hub=None)
        recorder = RecorderPool(
            db,
            paths,
            settings.get(),
            audio,
            on_motion_alert=alerts.handle_motion,
        )
        retention = RetentionService(db, paths, settings)
        hub = LiveHub()
        hub.bind(loop)
        multi_cam.set_hub(hub)
        ddns = DdnsService(settings, system_monitor)
        updates = UpdateService(settings)

        # Initialize v3 services
        ai_detection = AIDetectionManager(str(paths.data_dir / "models"))
        scheduler = ScheduleManager(multi_cam, recorder)
        rules_engine = ActionRuleEngine(multi_cam, settings)
        cloud_backup = CloudBackupManager(paths.data_dir, multi_cam)
        webhook_manager = WebhookManager()
        wizard = SetupWizard(multi_cam, settings, security) if not security.has_users() else None

        # Load v3 settings into services
        runtime = settings.get()
        scheduler.load_schedules(runtime.schedules)
        rules_engine.load_rules(runtime.rules)
        cloud_backup.load_backups(runtime.backup)
        webhook_manager.load_webhooks(runtime.webhooks)

        services = AppServices(
            startup=startup,
            paths=paths,
            db=db,
            settings=settings,
            security=security,
            audio=audio,
            recorder=recorder,
            multi_cam=multi_cam,
            retention=retention,
            hub=hub,
            alerts=alerts,
            ddns=ddns,
            system=system_monitor,
            updates=updates,
            scheduler=scheduler,
            rules_engine=rules_engine,
            cloud_backup=cloud_backup,
            webhook_manager=webhook_manager,
            wizard=wizard,
            ai_detection=ai_detection,
            frontend_dir=frontend,
        )
        app.state.services = services

        def on_settings_changed(new_settings) -> None:  # type: ignore[no-untyped-def]
            try:
                multi_cam.reconfigure_all(new_settings.cameras)
                recorder.configure(new_settings)
                audio.configure(new_settings.audio)
                ddns.reconfigure()

                # Update v3 services
                scheduler.load_schedules(new_settings.schedules)
                rules_engine.load_rules(new_settings.rules)
                cloud_backup.load_backups(new_settings.backup)
                webhook_manager.load_webhooks(new_settings.webhooks)

                LOG.info("Applied settings to cameras, recorder, audio, DDNS, scheduler, rules, backup, webhooks")
            except Exception:
                LOG.exception("Failed to apply runtime settings")

        settings.subscribe(on_settings_changed)

        # Attach cameras to recorder and hub
        multi_cam.attach(recorder, hub.publish_video)

        audio.set_publisher(hub.publish_audio)

        try:
            recorder.start()
            retention.start()
            audio.configure(settings.get().audio)
            multi_cam.start_all()
            ddns.start()
            system_monitor.public_ip_info(refresh=True)
            scheduler.start()
            cloud_backup.start()
            webhook_manager.start()

            # Download the default AI model only when ONNX Runtime is present.
            if ai_detection.is_available():
                try:
                    if download_yolo_model("yolov8n", str(paths.data_dir / "models")):
                        ai_detection.load_model("yolov8n", "yolov8n.onnx")
                except Exception:
                    LOG.info("AI detection model unavailable", exc_info=True)
            else:
                LOG.info("AI detection disabled (onnxruntime not installed)")

        except Exception:
            LOG.exception("Failed during service startup")
            with suppress(Exception):
                multi_cam.stop_all()
            with suppress(Exception):
                recorder.stop()
            with suppress(Exception):
                retention.stop()
            with suppress(Exception):
                audio.stop()
            with suppress(Exception):
                scheduler.stop()
            with suppress(Exception):
                cloud_backup.stop()
            with suppress(Exception):
                webhook_manager.stop()
            with suppress(Exception):
                await asyncio.to_thread(ddns.stop)
            db.dispose()
            raise

        async def housekeeping() -> None:
            while True:
                await asyncio.sleep(600)
                try:
                    await asyncio.to_thread(security.cleanup)
                except Exception:
                    LOG.exception("Session housekeeping failed")

        housekeeping_task = asyncio.create_task(housekeeping(), name="housekeeping")
        app.state.housekeeping_task = housekeeping_task

        scheme = "https" if startup.tls.enabled else "http"
        LOG.info(
            "Lycandrone listening on %s://%s:%s (data: %s, TLS: %s)",
            scheme,
            startup.host,
            startup.port,
            paths.data_dir,
            "on" if startup.tls.enabled else "off",
        )
        current = settings.get()
        cam_count = len([c for c in current.cameras.values() if c.enabled])
        LOG.info(
            "Active cameras: %d, recording mode %r",
            cam_count,
            current.recording.mode,
        )
        try:
            yield
        finally:
            LOG.info("Shutting down Lycandrone Server")
            housekeeping_task.cancel()
            with suppress(asyncio.CancelledError):
                await housekeeping_task
            with suppress(Exception):
                await asyncio.to_thread(ddns.stop)
            with suppress(Exception):
                await asyncio.to_thread(multi_cam.stop_all)
            with suppress(Exception):
                await asyncio.to_thread(scheduler.stop)
            with suppress(Exception):
                await asyncio.to_thread(cloud_backup.stop)
            with suppress(Exception):
                await asyncio.to_thread(webhook_manager.stop)
            with suppress(Exception):
                await asyncio.to_thread(retention.stop)
            with suppress(Exception):
                await asyncio.to_thread(recorder.stop)
            with suppress(Exception):
                await asyncio.to_thread(audio.stop)
            alerts.wait(5)
            with suppress(Exception):
                await asyncio.to_thread(db.dispose)
            LOG.info("Lycandrone Server stopped after %s", format_duration(services.uptime_seconds))

    app.router.lifespan_context = lifespan

    @app.middleware("http")
    async def security_and_cache_middleware(request: Request, call_next):
        services: Optional[AppServices] = getattr(request.app.state, "services", None)
        if services is None:
            return await call_next(request)
        ip = services.security.client_ip(request)
        if not services.security.ip_allowed(ip):
            if request.url.path.startswith("/api/"):
                return JSONResponse({"detail": "Your IP address is not allowed"}, status_code=403)
            return PlainTextResponse("Access denied: your IP address is not allow-listed.", status_code=403)
        if request.method not in {"GET", "HEAD", "OPTIONS"} and not services.security.same_origin(request):
            return JSONResponse({"detail": "Cross-origin request rejected"}, status_code=403)
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > 2 * 1024 * 1024:
                    return JSONResponse({"detail": "Request body too large"}, status_code=413)
            except ValueError:
                pass
        request.state.auth = services.security.session_from_request(request)
        response = await call_next(request)
        for name, value in security_headers(is_https(startup)).items():
            response.headers.setdefault(name, value)
        path = request.url.path
        if path.startswith("/static/vendor/") or path.startswith("/static/fonts/"):
            response.headers.setdefault("Cache-Control", "public, max-age=604800, immutable")
        elif path.startswith("/static/"):
            response.headers.setdefault("Cache-Control", "public, max-age=300")
        else:
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException):
        return _http_error_response(request, exc)

    if startup.allowed_hosts and "*" not in startup.allowed_hosts:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=startup.allowed_hosts)

    static_dir = frontend / "static"
    static_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    app.include_router(auth.router)
    app.include_router(pages.router)
    app.include_router(settings_api.router)
    app.include_router(recordings.router)
    app.include_router(events.router)
    app.include_router(users.router)
    app.include_router(logs.router)
    app.include_router(system.router)
    app.include_router(guard.router)
    app.include_router(streaming_router)
    app.include_router(v3.router)
    app.include_router(v3.wizard_router)

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon(request: Request):
        from fastapi.responses import FileResponse

        icon = frontend / "static" / "img" / "favicon.svg"
        if icon.is_file():
            return FileResponse(icon, media_type="image/svg+xml")
        raise HTTPException(status_code=404)

    return app
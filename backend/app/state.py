"""Application service container shared by the API routers and lifespan."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import __version__
from .alerts import AlertService
from .audio import AudioManager
from .camera import CameraManager
from .config import AppPaths, StartupConfig
from .database import Database
from .ddns import DdnsService
from .recording import Recorder
from .retention import RetentionService
from .security import SecurityService
from .settings_store import SettingsStore
from .streaming import LiveHub
from .system import SystemMonitor
from .updates import UpdateService


@dataclass
class AppServices:
    startup: StartupConfig
    paths: AppPaths
    db: Database
    settings: SettingsStore
    security: SecurityService
    audio: AudioManager
    recorder: Recorder
    camera: CameraManager
    camera_secondary: Optional[CameraManager]
    retention: RetentionService
    hub: LiveHub
    alerts: AlertService
    ddns: DdnsService
    system: SystemMonitor
    updates: UpdateService
    frontend_dir: Path
    version: str = __version__
    started_at: float = field(default_factory=time.time)
    started_mono: float = field(default_factory=time.monotonic)
    stop_event: object | None = None

    @property
    def uptime_seconds(self) -> float:
        return max(0.0, time.monotonic() - self.started_mono)

    def camera_statuses(self) -> list[dict]:
        """Return the primary feed plus the optional secondary feed."""

        primary = self.camera.status()
        primary["enabled"] = True
        statuses = [primary]
        secondary = self.camera_secondary
        if secondary is not None:
            status = secondary.status()
            enabled = bool(self.settings.get().secondary_camera.enabled)
            status["enabled"] = enabled
            if not enabled:
                status["online"] = False
                status["error"] = "Secondary camera is disabled"
            statuses.append(status)
        return statuses

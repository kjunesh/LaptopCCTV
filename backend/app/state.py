"""Application service container shared by the API routers and lifespan."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import __version__
from .ai_detection import AIDetectionManager
from .alerts import AlertService
from .audio import AudioManager
from .camera import CameraManager
from .cloud import CloudBackupManager, WebhookManager
from .config import AppPaths, StartupConfig
from .database import Database
from .ddns import DdnsService
from .multicam import MultiCameraManager, SetupWizard
from .recording import RecorderPool
from .retention import RetentionService
from .scheduler import ActionRuleEngine, ScheduleManager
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
    recorder: RecorderPool
    multi_cam: MultiCameraManager
    retention: RetentionService
    hub: LiveHub
    alerts: AlertService
    ddns: DdnsService
    system: SystemMonitor
    updates: UpdateService
    scheduler: ScheduleManager
    rules_engine: ActionRuleEngine
    cloud_backup: CloudBackupManager
    webhook_manager: WebhookManager
    wizard: Optional[SetupWizard]
    ai_detection: AIDetectionManager
    frontend_dir: Path
    version: str = __version__
    started_at: float = field(default_factory=time.time)
    started_mono: float = field(default_factory=time.monotonic)
    stop_event: object | None = None

    @property
    def uptime_seconds(self) -> float:
        return max(0.0, time.monotonic() - self.started_mono)

    def camera_statuses(self) -> list[dict]:
        """Return status for all cameras."""
        return self.multi_cam.get_all_status()

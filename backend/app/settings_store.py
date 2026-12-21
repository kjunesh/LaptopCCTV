"""Validated runtime settings stored as JSON in SQLite.

Startup-only values (host, port, TLS certificates) live in config/config.json;
everything an administrator can change while the service is running lives here.

v3: Multi-camera support with camera dict, groups, profiles, schedules, rules.
"""

from __future__ import annotations

import copy
import ipaddress
import json
import logging
import re
import threading
import uuid
from collections.abc import Iterable
from typing import Any, Callable, Literal, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import select

from .database import Database
from .models import Setting
from .utils import parse_camera_source, utcnow, validate_camera_name

LOG = logging.getLogger("laptopcctv.settings")

MASK = "********"
MAX_CAMERAS = 4
SECRET_PATHS = (
    "alerts.telegram_token",
    "alerts.smtp_password",
    "alerts.whatsapp_webhook_secret",
    "ddns.token",
    "ddns.password",
    "backup.config",
    "webhooks.secret",
)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class CameraV3Settings(BaseModel):
    """Per-camera settings for v3 multi-camera support."""
    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: str(uuid.uuid4())[:8])
    name: str = "Camera"
    type: Literal["local", "ip", "virtual"] = "local"
    source: str = "0"
    backend: Literal["auto", "dshow", "msmf", "any", "rtsp", "http", "onvif"] = "auto"
    enabled: bool = True
    group_id: Optional[str] = None
    profile_id: Optional[str] = None

    width: int = Field(1280, ge=320, le=3840)
    height: int = Field(720, ge=240, le=2160)
    fps: int = Field(15, ge=1, le=60)
    fourcc: str = "MJPG"
    stream_fps: int = Field(10, ge=1, le=30)
    jpeg_quality: int = Field(70, ge=40, le=95)
    low_stream_width: int = Field(640, ge=320, le=1280)
    low_stream_fps: int = Field(5, ge=1, le=15)
    low_stream_quality: int = Field(55, ge=30, le=90)
    snapshot_quality: int = Field(90, ge=50, le=95)
    brightness: int = Field(100, ge=50, le=200)

    # Software low-light enhancement.  The camera still needs some light;
    # this lifts detail and suppresses noise in dim scenes.
    night_vision_enabled: bool = False
    night_vision_mode: Literal["auto", "mono", "green"] = "auto"
    night_vision_strength: int = Field(70, ge=0, le=100)
    night_vision_threshold: int = Field(50, ge=0, le=120)

    auto_fallback: bool = True

    onvif_config: Optional[dict] = None
    ptz_presets: list[dict] = Field(default_factory=list)

    audio_enabled: bool = False
    audio_device: str = ""
    audio_gain_db: float = Field(0, ge=-20, le=20)

    recording_enabled: bool = True
    motion_enabled: bool = True
    ai_detection_enabled: bool = False
    ai_model: str = "yolov8n"
    detection_zones: list[dict] = Field(default_factory=list)
    privacy_zones: list[dict] = Field(default_factory=list)

    metadata: dict = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return validate_camera_name(value)

    @field_validator("source")
    @classmethod
    def _source(cls, value: str) -> str:
        parse_camera_source(value)
        return value.strip()

    @field_validator("width", "height", "low_stream_width")
    @classmethod
    def _even(cls, value: int) -> int:
        return value - (value % 2)

    @field_validator("fourcc")
    @classmethod
    def _fourcc(cls, value: str) -> str:
        value = value.strip().upper()
        if value and len(value) != 4:
            raise ValueError("fourcc must be empty or exactly 4 characters")
        return value

    @model_validator(mode="after")
    def _limits(self) -> "CameraV3Settings":
        self.stream_fps = min(self.stream_fps, self.fps)
        self.low_stream_fps = min(self.low_stream_fps, self.stream_fps)
        self.low_stream_width = min(self.low_stream_width, self.width)
        return self


# Alias for backward compatibility with camera code
CameraSettings = CameraV3Settings


class CameraProfileSettings(BaseModel):
    """Camera profile (Day, Night, Low Bandwidth, etc.)."""
    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: str(uuid.uuid4())[:8])
    name: str = "Profile"
    width: int = Field(1920, ge=320, le=3840)
    height: int = Field(1080, ge=240, le=2160)
    fps: int = Field(15, ge=1, le=60)
    stream_fps: int = Field(10, ge=1, le=30)
    jpeg_quality: int = Field(70, ge=40, le=95)
    low_stream_width: int = Field(640, ge=320, le=1280)
    low_stream_fps: int = Field(5, ge=1, le=15)
    low_stream_quality: int = Field(55, ge=30, le=90)
    brightness: int = Field(100, ge=50, le=200)
    night_vision_enabled: bool = False
    night_vision_mode: Literal["auto", "mono", "green"] = "auto"
    night_vision_strength: int = Field(70, ge=0, le=100)
    night_vision_threshold: int = Field(50, ge=0, le=120)

    @field_validator("width", "height", "low_stream_width")
    @classmethod
    def _even(cls, value: int) -> int:
        return value - (value % 2)

    @model_validator(mode="after")
    def _limits(self) -> "CameraProfileSettings":
        self.stream_fps = min(self.stream_fps, self.fps)
        self.low_stream_fps = min(self.low_stream_fps, self.stream_fps)
        self.low_stream_width = min(self.low_stream_width, self.width)
        return self


class CameraGroupSettings(BaseModel):
    """Camera group (Indoor, Outdoor, Perimeter)."""
    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: str(uuid.uuid4())[:8])
    name: str = "Group"
    description: str = ""
    camera_ids: list[str] = Field(default_factory=list)


class AudioSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    record: bool = True
    live_enabled: bool = True
    device: str = ""
    gain_db: float = Field(0, ge=-20, le=20)
    high_pass_hz: int = Field(150, ge=0, le=500)
    noise_gate_enabled: bool = True
    noise_gate_threshold_db: float = Field(-40, ge=-80, le=-10)

    @field_validator("device")
    @classmethod
    def _device(cls, value: str) -> str:
        return value.strip()[:120]


class RecordingSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["off", "motion", "continuous"] = "motion"
    fps: int = Field(12, ge=1, le=30)
    segment_minutes: int = Field(10, ge=1, le=120)
    retention_days: int = Field(14, ge=1, le=3650)
    event_retention_days: int = Field(90, ge=1, le=3650)
    max_storage_gb: float = Field(50.0, ge=0.5, le=10000)
    bitrate_mbps: float = Field(2.0, ge=0.1, le=50)
    directory: str = ""

    @field_validator("directory")
    @classmethod
    def _directory(cls, value: str) -> str:
        value = value.strip().replace("\\", "/").strip("/")
        if not value:
            return ""
        parts = value.split("/")
        if any(part in {"", ".", ".."} for part in parts):
            raise ValueError("Recording directory must be a relative path without '..'")
        if len(value) > 200:
            raise ValueError("Recording directory path is too long")
        return value


class MotionSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    sensitivity: int = Field(50, ge=1, le=100)
    min_area_percent: float = Field(0.6, ge=0.05, le=25.0)
    cooldown_seconds: int = Field(10, ge=1, le=300)
    post_roll_seconds: int = Field(5, ge=1, le=60)
    consecutive_frames: int = Field(2, ge=1, le=10)
    save_snapshots: bool = True

    @property
    def pixel_threshold(self) -> int:
        return int(max(5, min(80, round(50 - (self.sensitivity * 0.5)))))


class SecuritySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ip_whitelist: list[str] = Field(default_factory=list)
    login_max_attempts: int = Field(5, ge=1, le=100)
    login_window_minutes: int = Field(15, ge=1, le=1440)
    session_hours: int = Field(12, ge=1, le=168)

    @field_validator("ip_whitelist")
    @classmethod
    def _whitelist(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        for raw in values:
            value = str(raw).strip()
            if not value:
                continue
            try:
                ipaddress.ip_network(value, strict=False)
            except ValueError as exc:
                raise ValueError(f"Invalid IP/CIDR in whitelist: {value}") from exc
            if value not in cleaned:
                cleaned.append(value)
        return cleaned[:100]


class AlertSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    telegram_enabled: bool = False
    telegram_token: str = ""
    telegram_chat_id: str = ""
    email_enabled: bool = False
    smtp_host: str = ""
    smtp_port: int = Field(587, ge=1, le=65535)
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_to: str = ""
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_provider: Literal["custom", "gmail", "outlook", "yahoo", "zoho"] = "custom"
    whatsapp_enabled: bool = False
    whatsapp_webhook_url: str = ""
    whatsapp_webhook_secret: str = ""
    cooldown_seconds: int = Field(300, ge=30, le=86400)
    attach_snapshot: bool = True

    @field_validator("smtp_to")
    @classmethod
    def _recipients(cls, value: str) -> str:
        value = value.strip()
        if not value:
            return ""
        recipients = [item.strip() for item in value.split(",") if item.strip()]
        for item in recipients:
            if not _EMAIL_RE.match(item):
                raise ValueError(f"Invalid recipient email: {item}")
        return ", ".join(recipients)

    @field_validator("smtp_from")
    @classmethod
    def _sender(cls, value: str) -> str:
        value = value.strip()
        if value and not _EMAIL_RE.match(value):
            raise ValueError("smtp_from must be a valid email address")
        return value

    @field_validator("whatsapp_webhook_url")
    @classmethod
    def _whatsapp_url(cls, value: str) -> str:
        value = value.strip()
        if not value:
            return ""
        if len(value) > 500:
            raise ValueError("WhatsApp webhook URL is too long")
        parsed = urlparse(value)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            raise ValueError("WhatsApp webhook URL must start with http:// or https://")
        return value

    @model_validator(mode="after")
    def _required(self) -> "AlertSettings":
        if self.telegram_enabled and (not self.telegram_token or not self.telegram_chat_id):
            raise ValueError("Telegram alerts require a bot token and chat ID")
        if self.email_enabled and not (self.smtp_host and self.smtp_to and self.smtp_from):
            raise ValueError("Email alerts require SMTP host, sender and at least one recipient")
        if self.whatsapp_enabled and not self.whatsapp_webhook_url:
            raise ValueError("WhatsApp webhook alerts require a webhook URL")
        return self


class DdnsSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    provider: Literal["duckdns", "noip", "custom"] = "duckdns"
    domain: str = ""
    token: str = ""
    username: str = ""
    password: str = ""
    custom_url: str = ""
    interval_minutes: int = Field(5, ge=5, le=1440)

    @model_validator(mode="after")
    def _required(self) -> "DdnsSettings":
        if not self.enabled:
            return self
        if self.provider == "duckdns" and (not self.domain or not self.token):
            raise ValueError("DuckDNS requires a domain and token")
        if self.provider == "noip" and (not self.domain or not self.username or not self.password):
            raise ValueError("No-IP requires a hostname, username and password")
        if self.provider == "custom":
            if not self.custom_url.startswith(("http://", "https://")) or "{ip}" not in self.custom_url:
                raise ValueError("Custom DDNS URL must start with http(s):// and contain {ip}")
        return self


class SystemSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    public_ip_enabled: bool = True
    public_ip_interval_minutes: int = Field(10, ge=5, le=1440)
    update_check_enabled: bool = True
    update_manifest_url: str = ""

    @field_validator("update_manifest_url")
    @classmethod
    def _manifest_url(cls, value: str) -> str:
        value = value.strip()
        if not value:
            return ""
        if len(value) > 500:
            raise ValueError("Update manifest URL is too long")
        parsed = urlparse(value)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Update manifest URL must start with http:// or https://")
        return value


class ScheduleSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: str(uuid.uuid4())[:8])
    name: str = "Schedule"
    camera_ids: list[str] = Field(default_factory=list)
    type: Literal["recording", "recording_mode", "motion", "profile", "privacy"] = "recording"
    cron_expression: str = "0 22 * * 1-5"
    config: dict = Field(default_factory=dict)
    timezone: str = "UTC"
    enabled: bool = True


class ActionRuleSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: str(uuid.uuid4())[:8])
    name: str = "Rule"
    trigger_type: Literal["motion", "ai_detection", "audio", "schedule", "camera_offline"] = "motion"
    trigger_config: dict = Field(default_factory=dict)
    actions: list[dict] = Field(default_factory=list)
    cooldown_seconds: int = Field(60, ge=1, le=86400)
    enabled: bool = True


class CloudBackupSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: str(uuid.uuid4())[:8])
    type: Literal["s3", "ftp", "webdav"] = "s3"
    config: dict = Field(default_factory=dict)
    schedule_cron: str = "0 3 * * *"
    filters: dict = Field(default_factory=dict)
    bandwidth_limit_kbps: Optional[int] = None
    enabled: bool = False
    last_run: Optional[str] = None
    last_status: Optional[str] = None


class WebhookSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: str(uuid.uuid4())[:8])
    name: str = "Webhook"
    url: str = ""
    events: list[str] = Field(default_factory=list)
    secret: str = ""
    retry_policy: dict = Field(default_factory=dict)
    enabled: bool = True


# v2 stored a single ``camera`` plus an optional ``secondary_camera``. v3 stores
# a ``cameras`` map keyed by camera id. Keeping the migration here means old
# settings.json/database rows keep working after an in-place upgrade.
_LEGACY_CAMERA_DEFAULTS = {
    "camera": ("primary", "RudraCam", True),
    "secondary_camera": ("secondary", "Laptop Webcam", False),
}


_NIGHT_PROFILE_DEFAULTS = {
    "night_vision_enabled": True,
    "night_vision_strength": 80,
    "night_vision_threshold": 60,
}


def _migrate_extra_cameras(cameras: Any) -> None:
    """Seed disabled slots for camera 3 and 4 on older installations."""

    if not isinstance(cameras, dict):
        return
    defaults = default_settings().cameras
    for cam_id in ("camera3", "camera4"):
        cameras.setdefault(cam_id, defaults[cam_id].model_dump())


def _migrate_night_profile(profiles: Any) -> None:
    """Give the built-in Night Vision profile its low-light defaults once.

    Older releases stored the profile without the night-vision fields.  Fill
    them only when they are absent, so an explicit user choice is preserved.
    """

    if not isinstance(profiles, dict):
        return
    night = profiles.get("night")
    if not isinstance(night, dict):
        return
    for key, value in _NIGHT_PROFILE_DEFAULTS.items():
        night.setdefault(key, value)


def _migrate_legacy_cameras(data: dict[str, Any]) -> dict[str, Any]:
    """Fold v2 ``camera`` / ``secondary_camera`` keys into the v3 map."""

    migrated = dict(data)
    cameras = migrated.get("cameras")
    cameras = dict(cameras) if isinstance(cameras, dict) else {}
    legacy_present = any(key in migrated for key in _LEGACY_CAMERA_DEFAULTS)
    if legacy_present:
        # v2 always had both a primary and a secondary camera object, so seed
        # them before applying the legacy values to keep validation equivalent.
        cameras.setdefault(
            "primary",
            {"id": "primary", "name": "RudraCam", "source": "0", "enabled": True},
        )
        cameras.setdefault(
            "secondary",
            {
                "id": "secondary",
                "name": "Laptop Webcam",
                "source": "1",
                "enabled": False,
                "fps": 10,
                "stream_fps": 8,
                "jpeg_quality": 65,
                "low_stream_width": 640,
                "low_stream_fps": 4,
                "low_stream_quality": 50,
            },
        )
    for legacy_key, (cam_id, default_name, default_enabled) in _LEGACY_CAMERA_DEFAULTS.items():
        legacy = migrated.pop(legacy_key, None)
        if not isinstance(legacy, dict):
            continue
        merged = dict(cameras.get(cam_id) or {})
        merged.update(legacy)
        merged.setdefault("id", cam_id)
        merged.setdefault("name", default_name)
        merged.setdefault("type", "local")
        merged.setdefault("enabled", default_enabled)
        cameras[cam_id] = merged
    migrated["cameras"] = cameras
    return migrated


class RuntimeSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cameras: dict[str, CameraV3Settings] = Field(default_factory=dict)
    profiles: dict[str, CameraProfileSettings] = Field(default_factory=dict)
    groups: dict[str, CameraGroupSettings] = Field(default_factory=dict)
    audio: AudioSettings = Field(default_factory=AudioSettings)
    recording: RecordingSettings = Field(default_factory=RecordingSettings)
    motion: MotionSettings = Field(default_factory=MotionSettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)
    alerts: AlertSettings = Field(default_factory=AlertSettings)
    ddns: DdnsSettings = Field(default_factory=DdnsSettings)
    system: SystemSettings = Field(default_factory=SystemSettings)
    schedules: dict[str, ScheduleSettings] = Field(default_factory=dict)
    rules: dict[str, ActionRuleSettings] = Field(default_factory=dict)
    backup: dict[str, CloudBackupSettings] = Field(default_factory=dict)
    webhooks: dict[str, WebhookSettings] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _accept_legacy_cameras(cls, data: Any) -> Any:
        if isinstance(data, dict):
            return _migrate_legacy_cameras(data)
        return data

    @model_validator(mode="after")
    def _validate_camera_sources(self) -> "RuntimeSettings":
        if len(self.cameras) > MAX_CAMERAS:
            raise ValueError(f"At most {MAX_CAMERAS} cameras are supported")
        sources = set()
        for cam in self.cameras.values():
            if cam.enabled:
                key = (cam.type, cam.source)
                if key in sources:
                    raise ValueError(f"Duplicate camera source: {cam.type}:{cam.source}")
                sources.add(key)
        return self

    # --- v2 compatibility views -------------------------------------------------
    # The current settings UI still posts ``camera.*`` / ``secondary_camera.*``
    # fields; these views keep that page working against the v3 camera map.
    @property
    def camera(self) -> CameraV3Settings:
        if "primary" in self.cameras:
            return self.cameras["primary"]
        if self.cameras:
            return next(iter(self.cameras.values()))
        return CameraV3Settings(id="primary", name="RudraCam", source="0")

    @property
    def secondary_camera(self) -> CameraV3Settings:
        if "secondary" in self.cameras:
            return self.cameras["secondary"]
        return CameraV3Settings(
            id="secondary",
            name="Laptop Webcam",
            source="1",
            enabled=False,
            fps=10,
            stream_fps=8,
            jpeg_quality=65,
            low_stream_width=640,
            low_stream_fps=4,
            low_stream_quality=50,
        )


def default_settings() -> RuntimeSettings:
    defaults = RuntimeSettings(
        cameras={
            "primary": CameraV3Settings(id="primary", name="RudraCam", source="0", enabled=True),
            "secondary": CameraV3Settings(
                id="secondary",
                name="Laptop Webcam",
                source="1",
                enabled=False,
                fps=10,
                stream_fps=8,
                jpeg_quality=65,
                low_stream_width=640,
                low_stream_fps=4,
                low_stream_quality=50,
            ),
            "camera3": CameraV3Settings(
                id="camera3", name="Camera 3", source="2", enabled=False,
                fps=10, stream_fps=8, jpeg_quality=65,
                low_stream_width=640, low_stream_fps=4, low_stream_quality=50,
            ),
            "camera4": CameraV3Settings(
                id="camera4", name="Camera 4", source="3", enabled=False,
                fps=10, stream_fps=8, jpeg_quality=65,
                low_stream_width=640, low_stream_fps=4, low_stream_quality=50,
            ),
        }
    )
    defaults.profiles = {
        "day": CameraProfileSettings(id="day", name="Daytime", width=1920, height=1080, fps=15, stream_fps=10, jpeg_quality=70, low_stream_width=640, low_stream_fps=5, low_stream_quality=55, night_vision_enabled=False),
        "night": CameraProfileSettings(id="night", name="Night Vision", width=1280, height=720, fps=10, stream_fps=8, jpeg_quality=60, low_stream_width=640, low_stream_fps=4, low_stream_quality=50, night_vision_enabled=True, night_vision_strength=80, night_vision_threshold=60),
        "low_bandwidth": CameraProfileSettings(id="low_bandwidth", name="Low Bandwidth", width=640, height=480, fps=5, stream_fps=3, jpeg_quality=40, low_stream_width=320, low_stream_fps=2, low_stream_quality=30),
        "high_quality": CameraProfileSettings(id="high_quality", name="High Quality", width=2560, height=1440, fps=30, stream_fps=15, jpeg_quality=85, low_stream_width=1280, low_stream_fps=8, low_stream_quality=70),
    }
    return defaults


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value
    return base


def _merge_known(defaults: dict[str, Any], stored: dict[str, Any]) -> dict[str, Any]:
    """Ignore removed keys while preserving values for known settings."""

    merged = copy.deepcopy(defaults)
    for key, value in stored.items():
        if key not in merged:
            continue
        if isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = _merge_known(merged[key], value)
        else:
            merged[key] = value
    return merged


def _get_path(data: dict[str, Any], path: str) -> Any:
    current: Any = data
    for part in path.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _set_path(data: dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    current = data
    for part in parts[:-1]:
        current = current.setdefault(part, {})
    current[parts[-1]] = value


class SettingsStore:
    """Thread-safe settings cache with listener notifications."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._lock = threading.RLock()
        self._listeners: list[Callable[[RuntimeSettings], None]] = []
        self._settings = self._load()

    def _load(self) -> RuntimeSettings:
        with self._db.session() as session:
            row = session.get(Setting, "runtime")
            if row is None:
                defaults = default_settings()
                session.add(Setting(key="runtime", value=defaults.model_dump_json(), updated_at=utcnow()))
                return defaults
            try:
                stored = json.loads(row.value)
            except json.JSONDecodeError:
                LOG.error("Runtime settings JSON is corrupt; restoring defaults")
                defaults = default_settings()
                row.value = defaults.model_dump_json()
                row.updated_at = utcnow()
                return defaults
        stored = _migrate_legacy_cameras(stored if isinstance(stored, dict) else {})
        merged = _merge_known(default_settings().model_dump(), stored)
        # These are id-keyed maps; keep entries that are not in the defaults
        # (for example cameras added through the v3 API).
        for map_key in ("cameras", "profiles", "groups", "schedules", "rules", "backup", "webhooks"):
            value = stored.get(map_key)
            if isinstance(value, dict):
                merged[map_key] = copy.deepcopy(value)
        _migrate_night_profile(merged.get("profiles"))
        _migrate_extra_cameras(merged.get("cameras"))
        try:
            return RuntimeSettings.model_validate(merged)
        except ValidationError as exc:
            LOG.error("Stored settings failed validation; using defaults: %s", exc)
            return default_settings()

    def get(self) -> RuntimeSettings:
        with self._lock:
            return self._settings.model_copy(deep=True)

    def public_dict(self) -> dict[str, Any]:
        with self._lock:
            data = self._settings.model_dump()
            # Keep the v2 settings page working until it is migrated to the
            # v3 camera map.
            data["camera"] = copy.deepcopy(data.get("cameras", {}).get("primary", {}))
            data["secondary_camera"] = copy.deepcopy(
                data.get("cameras", {}).get("secondary", {})
            )
        secret_status: dict[str, bool] = {}
        for path in SECRET_PATHS:
            value = _get_path(data, path)
            secret_status[path] = bool(value)
            if value:
                _set_path(data, path, MASK)
        return {"settings": data, "secret_status": secret_status, "mask": MASK}

    def update(
        self, patch: dict[str, Any], *, replace: Iterable[str] = ()
    ) -> RuntimeSettings:
        """Merge a (partial) settings object, validate and persist it.

        ``replace`` names top-level sections whose value must replace the
        stored section instead of being deep-merged.  Deleting an entry from a
        settings map (cameras, schedules, rules, ...) only works when the whole
        section is replaced, because a merge keeps keys missing from the patch.
        """

        if not isinstance(patch, dict):
            raise ValueError("Settings payload must be a JSON object")
        patch = copy.deepcopy(patch)
        clear_paths = patch.pop("clear_secrets", []) or []
        if not isinstance(clear_paths, list):
            raise ValueError("clear_secrets must be an array")
        for path in clear_paths:
            if path not in SECRET_PATHS:
                raise ValueError(f"Unknown secret field: {path}")
            _set_path(patch, path, "")

        with self._lock:
            current = self._settings.model_dump()
            # Masked secrets mean "leave the existing value untouched".
            for path in SECRET_PATHS:
                value = _get_path(patch, path)
                if value == MASK:
                    _set_path(patch, path, _get_path(current, path) or "")

        merged = _deep_merge(current, patch)
        for section in replace:
            if section in patch:
                merged[section] = copy.deepcopy(patch[section])
        validated = RuntimeSettings.model_validate(merged)

        with self._lock:
            payload = validated.model_dump_json()
            with self._db.session() as session:
                row = session.get(Setting, "runtime")
                if row is None:
                    session.add(Setting(key="runtime", value=payload, updated_at=utcnow()))
                else:
                    row.value = payload
                    row.updated_at = utcnow()
            self._settings = validated
            listeners = list(self._listeners)

        for listener in listeners:
            try:
                listener(validated.model_copy(deep=True))
            except Exception:
                LOG.exception("Settings listener failed")
        LOG.info("Runtime settings updated")
        return validated

    def subscribe(self, listener: Callable[[RuntimeSettings], None]) -> None:
        with self._lock:
            self._listeners.append(listener)

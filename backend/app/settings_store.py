"""Validated runtime settings stored as JSON in SQLite.

Startup-only values (host, port, TLS certificates) live in config/config.json;
everything an administrator can change while the service is running lives here.
"""

from __future__ import annotations

import copy
import ipaddress
import json
import logging
import re
import threading
from typing import Any, Callable, Literal, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import select

from .database import Database
from .models import Setting
from .utils import parse_camera_source, utcnow, validate_camera_name

LOG = logging.getLogger("laptopcctv.settings")

MASK = "********"
SECRET_PATHS = (
    "alerts.telegram_token",
    "alerts.smtp_password",
    "ddns.token",
    "ddns.password",
)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class CameraSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = "RudraCam"
    source: str = "0"
    backend: Literal["auto", "dshow", "msmf", "any"] = "auto"
    auto_fallback: bool = True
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
    def _limits(self) -> "CameraSettings":
        self.stream_fps = min(self.stream_fps, self.fps)
        self.low_stream_fps = min(self.low_stream_fps, self.stream_fps)
        self.low_stream_width = min(self.low_stream_width, self.width)
        return self


class SecondaryCameraSettings(CameraSettings):
    """Optional second camera used for live view only.

    Recording, motion events, alerts and audio stay attached to the primary
    camera so existing behaviour is unchanged.
    """

    enabled: bool = False
    name: str = "Laptop Webcam"
    source: str = "1"
    fps: int = 10
    stream_fps: int = 8
    jpeg_quality: int = 65
    low_stream_width: int = 640
    low_stream_fps: int = 4
    low_stream_quality: int = 50


class AudioSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    record: bool = True
    live_enabled: bool = True
    device: str = ""
    gain_db: float = Field(0, ge=-20, le=20)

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
        """Higher sensitivity means a lower per-pixel difference threshold."""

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

    @model_validator(mode="after")
    def _required(self) -> "AlertSettings":
        if self.telegram_enabled and (not self.telegram_token or not self.telegram_chat_id):
            raise ValueError("Telegram alerts require a bot token and chat ID")
        if self.email_enabled and not (self.smtp_host and self.smtp_to and self.smtp_from):
            raise ValueError("Email alerts require SMTP host, sender and at least one recipient")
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


class RuntimeSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    camera: CameraSettings = Field(default_factory=CameraSettings)
    secondary_camera: SecondaryCameraSettings = Field(default_factory=SecondaryCameraSettings)
    audio: AudioSettings = Field(default_factory=AudioSettings)
    recording: RecordingSettings = Field(default_factory=RecordingSettings)
    motion: MotionSettings = Field(default_factory=MotionSettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)
    alerts: AlertSettings = Field(default_factory=AlertSettings)
    ddns: DdnsSettings = Field(default_factory=DdnsSettings)
    system: SystemSettings = Field(default_factory=SystemSettings)

    @model_validator(mode="after")
    def _distinct_cameras(self) -> "RuntimeSettings":
        if (
            self.secondary_camera.enabled
            and self.secondary_camera.source.strip() == self.camera.source.strip()
        ):
            raise ValueError("Primary and secondary cameras must use different sources")
        return self


def default_settings() -> RuntimeSettings:
    return RuntimeSettings()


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
        merged = _merge_known(default_settings().model_dump(), stored if isinstance(stored, dict) else {})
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
        secret_status: dict[str, bool] = {}
        for path in SECRET_PATHS:
            value = _get_path(data, path)
            secret_status[path] = bool(value)
            if value:
                _set_path(data, path, MASK)
        return {"settings": data, "secret_status": secret_status, "mask": MASK}

    def update(self, patch: dict[str, Any]) -> RuntimeSettings:
        """Merge a (partial) settings object, validate and persist it."""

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

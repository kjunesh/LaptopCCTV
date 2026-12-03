"""SQLAlchemy ORM models for Lycandrone Server."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from .utils import utcnow


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(16), default="admin", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    password_changed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    sessions: Mapped[list["AuthSession"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<User {self.username!r} role={self.role}>"


class AuthSession(Base):
    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    csrf_token: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    ip: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    user_agent: Mapped[str] = mapped_column(String(300), default="", nullable=False)

    user: Mapped[User] = relationship(back_populates="sessions")


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class Recording(Base):
    __tablename__ = "recordings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, index=True, nullable=False)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    thumbnail_path: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    duration_s: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    mode: Mapped[str] = mapped_column(String(16), default="motion", nullable=False)
    has_audio: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="recording", nullable=False)
    camera_name: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    events: Mapped[list["MotionEvent"]] = relationship(back_populates="recording")

    __table_args__ = (Index("ix_recordings_started_status", "started_at", "status"),)


class MotionEvent(Base):
    __tablename__ = "motion_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, index=True, nullable=False)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    area_percent: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    snapshot_path: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    recording_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("recordings.id", ondelete="SET NULL"), index=True, nullable=True
    )
    camera_name: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    alert_sent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    details: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    recording: Mapped[Optional[Recording]] = relationship(back_populates="events")


class LoginAttempt(Base):
    __tablename__ = "login_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ip: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    username: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    success: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    attempted_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True, nullable=False)

    __table_args__ = (Index("ix_login_ip_time", "ip", "attempted_at"),)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True, nullable=False)
    user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    username: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    ip: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    action: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="", nullable=False)


# v3 multi-camera models
class Camera(Base):
    __tablename__ = "cameras"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    camera_id: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    type: Mapped[str] = mapped_column(String(16), default="local", nullable=False)
    source: Mapped[str] = mapped_column(String(500), default="0", nullable=False)
    backend: Mapped[str] = mapped_column(String(16), default="auto", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    group_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    profile_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)

    width: Mapped[int] = mapped_column(Integer, default=1280, nullable=False)
    height: Mapped[int] = mapped_column(Integer, default=720, nullable=False)
    fps: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    fourcc: Mapped[str] = mapped_column(String(4), default="MJPG", nullable=False)
    stream_fps: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    jpeg_quality: Mapped[int] = mapped_column(Integer, default=70, nullable=False)
    low_stream_width: Mapped[int] = mapped_column(Integer, default=640, nullable=False)
    low_stream_fps: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    low_stream_quality: Mapped[int] = mapped_column(Integer, default=55, nullable=False)
    snapshot_quality: Mapped[int] = mapped_column(Integer, default=90, nullable=False)
    brightness: Mapped[int] = mapped_column(Integer, default=100, nullable=False)

    auto_fallback: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    onvif_config: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    ptz_presets: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    audio_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    audio_device: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    audio_gain_db: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    recording_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    motion_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    ai_detection_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    ai_model: Mapped[str] = mapped_column(String(32), default="yolov8n", nullable=False)
    detection_zones: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    privacy_zones: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    metadata_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    __table_args__ = (
        Index("ix_cameras_group_id", "group_id"),
        Index("ix_cameras_profile_id", "profile_id"),
        Index("ix_cameras_enabled", "enabled"),
    )


class CameraProfile(Base):
    __tablename__ = "camera_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    width: Mapped[int] = mapped_column(Integer, default=1920, nullable=False)
    height: Mapped[int] = mapped_column(Integer, default=1080, nullable=False)
    fps: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    stream_fps: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    jpeg_quality: Mapped[int] = mapped_column(Integer, default=70, nullable=False)
    low_stream_width: Mapped[int] = mapped_column(Integer, default=640, nullable=False)
    low_stream_fps: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    low_stream_quality: Mapped[int] = mapped_column(Integer, default=55, nullable=False)
    brightness: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class CameraGroup(Base):
    __tablename__ = "camera_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    group_id: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    camera_ids_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class Schedule(Base):
    __tablename__ = "schedules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    schedule_id: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    camera_ids_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    type: Mapped[str] = mapped_column(String(16), default="recording", nullable=False)
    cron_expression: Mapped[str] = mapped_column(String(64), default="0 22 * * 1-5", nullable=False)
    config_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    __table_args__ = (
        Index("ix_schedules_enabled", "enabled"),
    )


class ActionRule(Base):
    __tablename__ = "action_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    rule_id: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    trigger_type: Mapped[str] = mapped_column(String(32), default="motion", nullable=False)
    trigger_config_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    actions_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    cooldown_seconds: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    __table_args__ = (
        Index("ix_action_rules_enabled", "enabled"),
        Index("ix_action_rules_trigger_type", "trigger_type"),
    )


class CloudBackup(Base):
    __tablename__ = "cloud_backups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    backup_id: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    type: Mapped[str] = mapped_column(String(16), default="s3", nullable=False)
    config_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    schedule_cron: Mapped[str] = mapped_column(String(64), default="0 3 * * *", nullable=False)
    filters_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    bandwidth_limit_kbps: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_run: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    last_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class Webhook(Base):
    __tablename__ = "webhooks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    webhook_id: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    events_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    secret: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    retry_policy_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    __table_args__ = (
        Index("ix_webhooks_enabled", "enabled"),
    )

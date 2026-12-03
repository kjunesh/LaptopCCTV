-- Laptop CCTV Server - SQLite schema
--
-- This file mirrors the SQLAlchemy models in backend/app/models.py and is
-- provided for documentation, backups and manual database inspection.  The
-- application creates the same schema automatically on first start, so an
-- installer or operator does not need to run this file.
--
-- Usage:
--   sqlite3 database/laptop_cctv.db < database/schema.sql
--
-- Timestamps are stored as naive UTC dates/times in SQLite.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER NOT NULL,
    username VARCHAR(64) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    role VARCHAR(16) NOT NULL,
    is_active BOOLEAN NOT NULL,
    created_at DATETIME NOT NULL,
    last_login_at DATETIME,
    password_changed_at DATETIME,
    PRIMARY KEY (id)
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_users_username ON users (username);

CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER NOT NULL,
    token_hash VARCHAR(64) NOT NULL,
    csrf_token VARCHAR(64) NOT NULL,
    user_id INTEGER NOT NULL,
    created_at DATETIME NOT NULL,
    expires_at DATETIME NOT NULL,
    last_seen_at DATETIME NOT NULL,
    ip VARCHAR(64) NOT NULL,
    user_agent VARCHAR(300) NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_sessions_token_hash ON sessions (token_hash);
CREATE INDEX IF NOT EXISTS ix_sessions_user_id ON sessions (user_id);
CREATE INDEX IF NOT EXISTS ix_sessions_expires_at ON sessions (expires_at);

CREATE TABLE IF NOT EXISTS settings (
    "key" VARCHAR(64) NOT NULL,
    value TEXT NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY ("key")
);

CREATE TABLE IF NOT EXISTS recordings (
    id INTEGER NOT NULL,
    started_at DATETIME NOT NULL,
    ended_at DATETIME,
    path VARCHAR(500) NOT NULL,
    thumbnail_path VARCHAR(500),
    duration_s FLOAT NOT NULL,
    size_bytes INTEGER NOT NULL,
    mode VARCHAR(16) NOT NULL,
    has_audio BOOLEAN NOT NULL,
    status VARCHAR(16) NOT NULL,
    camera_name VARCHAR(80) NOT NULL,
    error TEXT,
    PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS ix_recordings_started_at ON recordings (started_at);
CREATE INDEX IF NOT EXISTS ix_recordings_started_status ON recordings (started_at, status);

CREATE TABLE IF NOT EXISTS motion_events (
    id INTEGER NOT NULL,
    occurred_at DATETIME NOT NULL,
    ended_at DATETIME,
    area_percent FLOAT NOT NULL,
    snapshot_path VARCHAR(500),
    recording_id INTEGER,
    camera_name VARCHAR(80) NOT NULL,
    alert_sent BOOLEAN NOT NULL,
    details TEXT,
    PRIMARY KEY (id),
    FOREIGN KEY (recording_id) REFERENCES recordings (id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS ix_motion_events_occurred_at ON motion_events (occurred_at);
CREATE INDEX IF NOT EXISTS ix_motion_events_recording_id ON motion_events (recording_id);

CREATE TABLE IF NOT EXISTS login_attempts (
    id INTEGER NOT NULL,
    ip VARCHAR(64) NOT NULL,
    username VARCHAR(64) NOT NULL,
    success BOOLEAN NOT NULL,
    attempted_at DATETIME NOT NULL,
    PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS ix_login_attempts_ip ON login_attempts (ip);
CREATE INDEX IF NOT EXISTS ix_login_attempts_attempted_at ON login_attempts (attempted_at);
CREATE INDEX IF NOT EXISTS ix_login_ip_time ON login_attempts (ip, attempted_at);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER NOT NULL,
    at DATETIME NOT NULL,
    user_id INTEGER,
    username VARCHAR(64) NOT NULL,
    ip VARCHAR(64) NOT NULL,
    action VARCHAR(64) NOT NULL,
    detail TEXT NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS ix_audit_logs_at ON audit_logs (at);
CREATE INDEX IF NOT EXISTS ix_audit_logs_action ON audit_logs (action);

-- v3 multi-camera tables
CREATE TABLE IF NOT EXISTS cameras (
    id INTEGER NOT NULL,
    camera_id VARCHAR(32) NOT NULL,
    name VARCHAR(80) NOT NULL,
    type VARCHAR(16) NOT NULL DEFAULT 'local',
    source VARCHAR(500) NOT NULL DEFAULT '0',
    backend VARCHAR(16) NOT NULL DEFAULT 'auto',
    enabled BOOLEAN NOT NULL DEFAULT 1,
    group_id VARCHAR(32),
    profile_id VARCHAR(32),

    width INTEGER NOT NULL DEFAULT 1280,
    height INTEGER NOT NULL DEFAULT 720,
    fps INTEGER NOT NULL DEFAULT 15,
    fourcc VARCHAR(4) NOT NULL DEFAULT 'MJPG',
    stream_fps INTEGER NOT NULL DEFAULT 10,
    jpeg_quality INTEGER NOT NULL DEFAULT 70,
    low_stream_width INTEGER NOT NULL DEFAULT 640,
    low_stream_fps INTEGER NOT NULL DEFAULT 5,
    low_stream_quality INTEGER NOT NULL DEFAULT 55,
    snapshot_quality INTEGER NOT NULL DEFAULT 90,
    brightness INTEGER NOT NULL DEFAULT 100,

    auto_fallback BOOLEAN NOT NULL DEFAULT 1,

    onvif_config TEXT,
    ptz_presets TEXT,

    audio_enabled BOOLEAN NOT NULL DEFAULT 0,
    audio_device VARCHAR(120) NOT NULL DEFAULT '',
    audio_gain_db FLOAT NOT NULL DEFAULT 0.0,

    recording_enabled BOOLEAN NOT NULL DEFAULT 1,
    motion_enabled BOOLEAN NOT NULL DEFAULT 1,
    ai_detection_enabled BOOLEAN NOT NULL DEFAULT 0,
    ai_model VARCHAR(32) NOT NULL DEFAULT 'yolov8n',
    detection_zones TEXT,
    privacy_zones TEXT,

    metadata_json TEXT,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY (id)
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_cameras_camera_id ON cameras (camera_id);
CREATE INDEX IF NOT EXISTS ix_cameras_group_id ON cameras (group_id);
CREATE INDEX IF NOT EXISTS ix_cameras_profile_id ON cameras (profile_id);
CREATE INDEX IF NOT EXISTS ix_cameras_enabled ON cameras (enabled);

CREATE TABLE IF NOT EXISTS camera_profiles (
    id INTEGER NOT NULL,
    profile_id VARCHAR(32) NOT NULL,
    name VARCHAR(80) NOT NULL,
    width INTEGER NOT NULL DEFAULT 1920,
    height INTEGER NOT NULL DEFAULT 1080,
    fps INTEGER NOT NULL DEFAULT 15,
    stream_fps INTEGER NOT NULL DEFAULT 10,
    jpeg_quality INTEGER NOT NULL DEFAULT 70,
    low_stream_width INTEGER NOT NULL DEFAULT 640,
    low_stream_fps INTEGER NOT NULL DEFAULT 5,
    low_stream_quality INTEGER NOT NULL DEFAULT 55,
    brightness INTEGER NOT NULL DEFAULT 100,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY (id)
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_camera_profiles_profile_id ON camera_profiles (profile_id);

CREATE TABLE IF NOT EXISTS camera_groups (
    id INTEGER NOT NULL,
    group_id VARCHAR(32) NOT NULL,
    name VARCHAR(80) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    camera_ids_json TEXT NOT NULL DEFAULT '[]',
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY (id)
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_camera_groups_group_id ON camera_groups (group_id);

CREATE TABLE IF NOT EXISTS schedules (
    id INTEGER NOT NULL,
    schedule_id VARCHAR(32) NOT NULL,
    name VARCHAR(80) NOT NULL,
    camera_ids_json TEXT NOT NULL DEFAULT '[]',
    type VARCHAR(16) NOT NULL DEFAULT 'recording',
    cron_expression VARCHAR(64) NOT NULL DEFAULT '0 22 * * 1-5',
    config_json TEXT NOT NULL DEFAULT '{}',
    timezone VARCHAR(64) NOT NULL DEFAULT 'UTC',
    enabled BOOLEAN NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY (id)
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_schedules_schedule_id ON schedules (schedule_id);
CREATE INDEX IF NOT EXISTS ix_schedules_enabled ON schedules (enabled);

CREATE TABLE IF NOT EXISTS action_rules (
    id INTEGER NOT NULL,
    rule_id VARCHAR(32) NOT NULL,
    name VARCHAR(80) NOT NULL,
    trigger_type VARCHAR(32) NOT NULL DEFAULT 'motion',
    trigger_config_json TEXT NOT NULL DEFAULT '{}',
    actions_json TEXT NOT NULL DEFAULT '[]',
    cooldown_seconds INTEGER NOT NULL DEFAULT 60,
    enabled BOOLEAN NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY (id)
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_action_rules_rule_id ON action_rules (rule_id);
CREATE INDEX IF NOT EXISTS ix_action_rules_enabled ON action_rules (enabled);
CREATE INDEX IF NOT EXISTS ix_action_rules_trigger_type ON action_rules (trigger_type);

CREATE TABLE IF NOT EXISTS cloud_backups (
    id INTEGER NOT NULL,
    backup_id VARCHAR(32) NOT NULL,
    type VARCHAR(16) NOT NULL DEFAULT 's3',
    config_json TEXT NOT NULL DEFAULT '{}',
    schedule_cron VARCHAR(64) NOT NULL DEFAULT '0 3 * * *',
    filters_json TEXT NOT NULL DEFAULT '{}',
    bandwidth_limit_kbps INTEGER,
    enabled BOOLEAN NOT NULL DEFAULT 0,
    last_run VARCHAR(32),
    last_status VARCHAR(32),
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY (id)
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_cloud_backups_backup_id ON cloud_backups (backup_id);

CREATE TABLE IF NOT EXISTS webhooks (
    id INTEGER NOT NULL,
    webhook_id VARCHAR(32) NOT NULL,
    name VARCHAR(80) NOT NULL,
    url VARCHAR(500) NOT NULL DEFAULT '',
    events_json TEXT NOT NULL DEFAULT '[]',
    secret VARCHAR(255) NOT NULL DEFAULT '',
    retry_policy_json TEXT NOT NULL DEFAULT '{}',
    enabled BOOLEAN NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY (id)
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_webhooks_webhook_id ON webhooks (webhook_id);
CREATE INDEX IF NOT EXISTS ix_webhooks_enabled ON webhooks (enabled);

PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
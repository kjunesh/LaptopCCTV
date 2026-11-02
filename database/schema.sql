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

PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;

"""Tests for age/quota/disk retention, event cleanup and stale recovery."""

from __future__ import annotations

import os
import time
from datetime import timedelta
from pathlib import Path

import pytest

import app.retention as retention_module
from app.config import AppPaths
from app.database import Database
from app.models import MotionEvent, Recording
from app.retention import RetentionService
from app.settings_store import SettingsStore
from app.utils import utcnow


@pytest.fixture(autouse=True)
def disable_low_disk_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests use a tiny temp volume; keep the host's free space out of the math."""

    monkeypatch.setattr(retention_module, "LOW_DISK_BYTES", 0)
    monkeypatch.setattr(retention_module, "TARGET_FREE_BYTES", 0)


@pytest.fixture()
def retention(
    database: Database, paths: AppPaths, settings_store: SettingsStore
) -> RetentionService:
    return RetentionService(database, paths, settings_store)


def _add_recording(
    database: Database,
    paths: AppPaths,
    *,
    stem: str,
    started_at,
    status: str = "ready",
    size_bytes: int = 1024,
    relative: str = "",
    thumbnail: bool = True,
) -> tuple[int, Path, Path | None]:
    relative = relative or f"recordings/2026-11-02/{stem}.mp4"
    video = paths.data_dir / relative
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"video" * 100)

    thumbnail_path: str | None = None
    thumb_file: Path | None = None
    if thumbnail:
        thumbnail_path = f"snapshots/recordings/2026-11-02/{stem}.jpg"
        thumb_file = paths.data_dir / thumbnail_path
        thumb_file.parent.mkdir(parents=True, exist_ok=True)
        thumb_file.write_bytes(b"\xff\xd8\xff\xd9")

    with database.session() as db:
        row = Recording(
            started_at=started_at,
            ended_at=started_at + timedelta(seconds=8),
            path=relative,
            thumbnail_path=thumbnail_path,
            duration_s=8.0,
            size_bytes=size_bytes,
            mode="motion",
            has_audio=False,
            status=status,
            camera_name="Front Door",
        )
        db.add(row)
        db.flush()
        return row.id, video, thumb_file


def test_age_cleanup_removes_file_thumbnail_and_row(
    retention: RetentionService,
    database: Database,
    paths: AppPaths,
    settings_store: SettingsStore,
) -> None:
    settings_store.update({"recording": {"retention_days": 1}})
    recording_id, video, thumbnail = _add_recording(
        database,
        paths,
        stem="old",
        started_at=utcnow() - timedelta(days=10),
    )
    assert video.exists() and thumbnail is not None and thumbnail.exists()

    result = retention.cleanup()

    assert result["deleted_recordings"] == 1
    assert not video.exists()
    assert not thumbnail.exists()
    with database.session() as db:
        assert db.get(Recording, recording_id) is None


def test_recent_recording_is_kept(
    retention: RetentionService,
    database: Database,
    paths: AppPaths,
    settings_store: SettingsStore,
) -> None:
    settings_store.update({"recording": {"retention_days": 14}})
    recording_id, video, _thumb = _add_recording(
        database,
        paths,
        stem="recent",
        started_at=utcnow() - timedelta(days=2),
    )

    result = retention.cleanup()

    assert result["deleted_recordings"] == 0
    assert video.exists()
    with database.session() as db:
        assert db.get(Recording, recording_id) is not None


def test_quota_deletes_oldest_until_below_target(
    retention: RetentionService,
    database: Database,
    paths: AppPaths,
    settings_store: SettingsStore,
) -> None:
    # 0.5 GB quota => delete when ready bytes exceed 90% (460.8 MB).
    settings_store.update({"recording": {"retention_days": 30, "max_storage_gb": 0.5}})
    now = utcnow()
    old_id, old_video, _ = _add_recording(
        database,
        paths,
        stem="quota-old",
        started_at=now - timedelta(days=2),
        size_bytes=300 * 1024**2,
    )
    new_id, new_video, _ = _add_recording(
        database,
        paths,
        stem="quota-new",
        started_at=now - timedelta(days=1),
        size_bytes=300 * 1024**2,
    )

    result = retention.cleanup()

    assert result["deleted_recordings"] == 1
    assert not old_video.exists()
    assert new_video.exists()
    with database.session() as db:
        assert db.get(Recording, old_id) is None
        assert db.get(Recording, new_id) is not None


def test_event_retention_removes_old_events_and_snapshots(
    retention: RetentionService,
    database: Database,
    paths: AppPaths,
    settings_store: SettingsStore,
) -> None:
    settings_store.update({"recording": {"event_retention_days": 1}})
    now = utcnow()

    def add_event(stem: str, occurred_at):
        relative = f"snapshots/events/2026-11-02/{stem}.jpg"
        snapshot = paths.data_dir / relative
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        snapshot.write_bytes(b"\xff\xd8\xff\xd9")
        with database.session() as db:
            row = MotionEvent(
                occurred_at=occurred_at,
                area_percent=3.5,
                snapshot_path=relative,
                camera_name="Front Door",
            )
            db.add(row)
            db.flush()
            return row.id, snapshot

    old_id, old_snapshot = add_event("old-event", now - timedelta(days=5))
    new_id, new_snapshot = add_event("new-event", now - timedelta(hours=1))

    result = retention.cleanup()

    assert result["deleted_events"] == 1
    assert not old_snapshot.exists()
    assert new_snapshot.exists()
    with database.session() as db:
        assert db.get(MotionEvent, old_id) is None
        assert db.get(MotionEvent, new_id) is not None


def test_stale_in_progress_rows_are_marked_failed(
    retention: RetentionService,
    database: Database,
    paths: AppPaths,
) -> None:
    stale_id, _video, _ = _add_recording(
        database,
        paths,
        stem="stale",
        started_at=utcnow() - timedelta(hours=7),
        status="recording",
    )
    active_id, _video2, _ = _add_recording(
        database,
        paths,
        stem="active",
        started_at=utcnow() - timedelta(hours=1),
        status="recording",
    )

    retention.cleanup()

    with database.session() as db:
        stale = db.get(Recording, stale_id)
        active = db.get(Recording, active_id)
        assert stale is not None and stale.status == "failed"
        assert "unclean shutdown" in (stale.error or "")
        assert active is not None and active.status == "recording"


def test_paths_outside_data_dir_are_never_deleted(
    retention: RetentionService,
    database: Database,
    paths: AppPaths,
) -> None:
    outside = paths.data_dir.parent / "outside-recording.mp4"
    outside.write_bytes(b"do not delete me")
    recording_id, _video, _ = _add_recording(
        database,
        paths,
        stem="outside",
        started_at=utcnow() - timedelta(days=30),
        relative="../outside-recording.mp4",
        thumbnail=False,
    )

    result = retention.cleanup()

    # The metadata row is removed, but the outside file is left alone.
    assert result["deleted_recordings"] == 1
    assert outside.exists()
    with database.session() as db:
        assert db.get(Recording, recording_id) is None


def test_temp_cleanup_and_empty_date_folders(
    retention: RetentionService, paths: AppPaths
) -> None:
    old_temp = paths.temp_dir / "recording" / "old.tmp"
    old_temp.parent.mkdir(parents=True, exist_ok=True)
    old_temp.write_bytes(b"old")
    old_time = time.time() - 2 * 24 * 3600
    os.utime(old_temp, (old_time, old_time))

    new_temp = paths.temp_dir / "recording" / "new.tmp"
    new_temp.write_bytes(b"new")

    empty_day = paths.recordings_dir / "2026-01-01"
    empty_day.mkdir(parents=True, exist_ok=True)

    retention.cleanup()

    assert not old_temp.exists()
    assert new_temp.exists()
    assert not empty_day.exists()


def test_status_reports_configured_limits(
    retention: RetentionService, settings_store: SettingsStore
) -> None:
    settings_store.update(
        {
            "recording": {
                "retention_days": 7,
                "event_retention_days": 30,
                "max_storage_gb": 12.5,
            }
        }
    )
    retention.cleanup()
    status = retention.status()

    assert status["retention_days"] == 7
    assert status["event_retention_days"] == 30
    assert status["max_storage_gb"] == 12.5
    assert status["running"] is False
    assert "ran_at" in status
    assert "deleted_recordings" in status

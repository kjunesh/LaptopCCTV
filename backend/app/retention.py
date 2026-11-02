"""Background retention: age, total-storage quota, low disk and temp cleanup."""

from __future__ import annotations

import logging
import shutil
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Optional

from sqlalchemy import select

from .config import AppPaths
from .database import Database
from .models import MotionEvent, Recording
from .settings_store import SettingsStore
from .utils import utcnow

LOG = logging.getLogger("laptopcctv.retention")

LOW_DISK_BYTES = 1.5 * 1024**3
TARGET_FREE_BYTES = 2.5 * 1024**3


class RetentionService:
    def __init__(self, db: Database, paths: AppPaths, settings: SettingsStore) -> None:
        self.db = db
        self.paths = paths
        self.settings = settings
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._last_run = 0.0
        self._last_result: dict = {"deleted_recordings": 0, "deleted_events": 0, "freed_bytes": 0}

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="retention", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=10)

    def _run(self) -> None:
        # Let startup settle, then check every 30 minutes.
        if self._stop.wait(20):
            return
        while not self._stop.is_set():
            self.cleanup()
            if self._stop.wait(1800):
                break

    def cleanup(self) -> dict:
        if not self._lock.acquire(blocking=False):
            return self._last_result
        try:
            cfg = self.settings.get().recording
            now = utcnow()
            deleted_recordings = 0
            deleted_events = 0
            freed = 0

            age_cutoff = now - timedelta(days=cfg.retention_days)
            with self.db.session() as db:
                rows = db.scalars(
                    select(Recording)
                    .where(
                        Recording.started_at < age_cutoff,
                        Recording.status.in_(("ready", "failed")),
                    )
                    .order_by(Recording.started_at.asc())
                ).all()
                for row in rows:
                    if self._delete_recording(db, row):
                        deleted_recordings += 1
                        freed += row.size_bytes or 0

            # Total storage quota: remove oldest until below 90% of the limit.
            max_bytes = int(cfg.max_storage_gb * 1024**3)
            with self.db.session() as db:
                ready = db.scalars(
                    select(Recording)
                    .where(Recording.status == "ready")
                    .order_by(Recording.started_at.asc())
                ).all()
                total = sum(int(row.size_bytes or 0) for row in ready)
                usage = shutil.disk_usage(str(self.paths.data_dir))
                low_disk = usage.free < LOW_DISK_BYTES
                target = int(max_bytes * 0.9)
                for row in ready:
                    if total <= target and not low_disk:
                        break
                    before = int(row.size_bytes or 0)
                    if self._delete_recording(db, row):
                        deleted_recordings += 1
                        freed += before
                        total -= before
                        usage = shutil.disk_usage(str(self.paths.data_dir))
                        low_disk = usage.free < TARGET_FREE_BYTES

            # Remove old motion event rows and their snapshots.
            event_cutoff = now - timedelta(days=cfg.event_retention_days)
            with self.db.session() as db:
                events = db.scalars(
                    select(MotionEvent).where(MotionEvent.occurred_at < event_cutoff)
                ).all()
                for event in events:
                    path = self._safe_path(event.snapshot_path)
                    if path is not None:
                        try:
                            freed += path.stat().st_size
                            path.unlink(missing_ok=True)
                        except OSError:
                            pass
                    db.delete(event)
                    deleted_events += 1

            # Stranded records from an unclean shutdown.
            stale_cutoff = now - timedelta(hours=6)
            with self.db.session() as db:
                stale = db.scalars(
                    select(Recording).where(
                        Recording.started_at < stale_cutoff,
                        Recording.status.in_(("recording", "processing")),
                    )
                ).all()
                for row in stale:
                    row.status = "failed"
                    row.error = "Interrupted by an unclean shutdown"

            self._clean_temp()
            self._last_run = time.time()
            self._last_result = {
                "deleted_recordings": deleted_recordings,
                "deleted_events": deleted_events,
                "freed_bytes": freed,
                "ran_at": now.isoformat() + "Z",
            }
            if deleted_recordings or deleted_events:
                LOG.info(
                    "Retention removed %s recordings and %s events (%.1f MB freed)",
                    deleted_recordings,
                    deleted_events,
                    freed / 1024 / 1024,
                )
            return self._last_result
        except Exception:
            LOG.exception("Retention cleanup failed")
            return self._last_result
        finally:
            self._lock.release()

    def _delete_recording(self, db, row: Recording) -> bool:
        video = self._safe_path(row.path)
        thumbnail = self._safe_path(row.thumbnail_path)
        if video is not None and video.exists():
            try:
                video.unlink()
            except OSError:
                LOG.warning("Recording is in use; will retry: %s", video)
                return False
        if thumbnail is not None:
            try:
                thumbnail.unlink(missing_ok=True)
            except OSError:
                pass
        db.delete(row)
        return True

    def _safe_path(self, relative: Optional[str]) -> Optional[Path]:
        if not relative:
            return None
        candidate = (self.paths.data_dir / relative).resolve()
        try:
            candidate.relative_to(self.paths.data_dir.resolve())
        except ValueError:
            LOG.warning("Refusing to delete path outside data dir: %s", candidate)
            return None
        return candidate

    def _clean_temp(self) -> None:
        cutoff = time.time() - 24 * 3600
        try:
            for path in self.paths.temp_dir.rglob("*"):
                if path.is_file() and path.stat().st_mtime < cutoff:
                    try:
                        path.unlink()
                    except OSError:
                        pass
        except OSError:
            pass
        try:
            for path in self.paths.recordings_dir.rglob("*"):
                if path.is_dir():
                    try:
                        next(path.iterdir())
                    except StopIteration:
                        path.rmdir()
                    except OSError:
                        pass
        except OSError:
            pass

    def status(self) -> dict:
        cfg = self.settings.get().recording
        return {
            **self._last_result,
            "last_run": self._last_run,
            "running": bool(self._thread and self._thread.is_alive()),
            "retention_days": cfg.retention_days,
            "event_retention_days": cfg.event_retention_days,
            "max_storage_gb": cfg.max_storage_gb,
        }

"""Cloud backup and webhook system for Lycandrone v3."""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import requests

from .settings_store import CloudBackupSettings, WebhookSettings
from .multicam import MultiCameraManager

LOG = logging.getLogger("laptopcctv.cloud")


@dataclass
class BackupResult:
    success: bool
    files_uploaded: int = 0
    bytes_uploaded: int = 0
    error: str = ""
    duration_seconds: float = 0.0


class CloudBackupManager:
    """Manages cloud backup to S3, FTP, and WebDAV."""

    def __init__(self, data_dir: Path, multi_cam: MultiCameraManager) -> None:
        self._data_dir = data_dir
        self._multi_cam = multi_cam
        self._backups: dict[str, CloudBackupSettings] = {}
        self._lock = threading.Lock()
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    def load_backups(self, backups: dict[str, CloudBackupSettings]) -> None:
        with self._lock:
            self._backups = backups

    def add_backup(self, backup: CloudBackupSettings) -> None:
        with self._lock:
            self._backups[backup.id] = backup

    def remove_backup(self, backup_id: str) -> bool:
        with self._lock:
            self._backups.pop(backup_id, None)
        return True

    def start(self) -> None:
        if self._running:
            return

        self._stop.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        self._running = True
        LOG.info("Cloud backup manager started")

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)
        self._running = False
        LOG.info("Cloud backup manager stopped")

    def run_backup_now(self, backup_id: str) -> BackupResult:
        with self._lock:
            backup = self._backups.get(backup_id)
        if not backup:
            return BackupResult(success=False, error="Backup not found")

        return self._run_backup(backup)

    def get_backup_status(self, backup_id: str) -> Optional[dict]:
        with self._lock:
            backup = self._backups.get(backup_id)
        if not backup:
            return None
        return {
            "id": backup.id,
            "type": backup.type,
            "enabled": backup.enabled,
            "schedule_cron": backup.schedule_cron,
            "last_run": backup.last_run,
            "last_status": backup.last_status,
        }

    def _run_loop(self) -> None:
        while not self._stop.is_set():
            time.sleep(60)
            if self._stop.is_set():
                break

            with self._lock:
                backups = list(self._backups.values())

            for backup in backups:
                if not backup.enabled:
                    continue

                if self._should_run(backup):
                    LOG.info("Running scheduled backup: %s", backup.name)
                    result = self._run_backup(backup)
                    backup.last_run = datetime.now(timezone.utc).isoformat()
                    backup.last_status = "success" if result.success else f"failed: {result.error}"

    def _should_run(self, backup: CloudBackupSettings) -> bool:
        if not backup.last_run:
            return True

        try:
            last = datetime.fromisoformat(backup.last_run.replace("Z", "+00:00"))
            now = datetime.now(timezone.utc)
            interval = 24 * 3600  # Default daily

            cron = backup.schedule_cron
            if cron == "0 3 * * *":
                interval = 24 * 3600
            elif cron.startswith("0 */"):
                hours = int(cron.split()[1].split("/")[1])
                interval = hours * 3600

            return (now - last).total_seconds() >= interval
        except Exception:
            return True

    def _run_backup(self, backup: CloudBackupSettings) -> BackupResult:
        start = time.time()
        filters = backup.filters or {}

        try:
            if backup.type == "s3":
                return self._backup_s3(backup, filters)
            elif backup.type == "ftp":
                return self._backup_ftp(backup, filters)
            elif backup.type == "webdav":
                return self._backup_webdav(backup, filters)
            else:
                return BackupResult(success=False, error=f"Unknown backup type: {backup.type}")
        except Exception as exc:
            LOG.exception("Backup %s failed", backup.name)
            return BackupResult(success=False, error=str(exc), duration_seconds=time.time() - start)

    def _backup_s3(self, backup: CloudBackupSettings, filters: dict) -> BackupResult:
        import boto3
        from botocore.exceptions import ClientError

        config = backup.config
        s3 = boto3.client(
            "s3",
            endpoint_url=config.get("endpoint_url"),
            aws_access_key_id=config.get("access_key"),
            aws_secret_access_key=config.get("secret_key"),
            region_name=config.get("region", "us-east-1"),
        )
        bucket = config.get("bucket")
        prefix = config.get("prefix", "lycandrone/")

        files = self._collect_files(filters)
        uploaded = 0
        total_bytes = 0

        for file_path in files:
            rel_path = file_path.relative_to(self._data_dir)
            key = f"{prefix}{rel_path}"

            try:
                s3.upload_file(str(file_path), bucket, key)
                uploaded += 1
                total_bytes += file_path.stat().st_size
            except ClientError as exc:
                LOG.error("S3 upload failed for %s: %s", file_path, exc)

        return BackupResult(success=True, files_uploaded=uploaded, bytes_uploaded=total_bytes, duration_seconds=time.time() - start)

    def _backup_ftp(self, backup: CloudBackupSettings, filters: dict) -> BackupResult:
        from ftplib import FTP, FTP_TLS

        config = backup.config
        use_tls = config.get("tls", False)

        if use_tls:
            ftp = FTP_TLS()
        else:
            ftp = FTP()

        ftp.connect(config.get("host"), config.get("port", 21))
        ftp.login(config.get("username"), config.get("password"))

        if use_tls:
            ftp.prot_p()

        remote_dir = config.get("remote_dir", "/lycandrone")
        self._ftp_mkdirs(ftp, remote_dir)

        files = self._collect_files(filters)
        uploaded = 0
        total_bytes = 0

        for file_path in files:
            rel_path = file_path.relative_to(self._data_dir)
            remote_path = f"{remote_dir}/{rel_path}"

            try:
                self._ftp_mkdirs(ftp, str(rel_path.parent))
                with open(file_path, "rb") as f:
                    ftp.storbinary(f"STOR {remote_path}", f)
                uploaded += 1
                total_bytes += file_path.stat().st_size
            except Exception as exc:
                LOG.error("FTP upload failed for %s: %s", file_path, exc)

        ftp.quit()
        return BackupResult(success=True, files_uploaded=uploaded, bytes_uploaded=total_bytes, duration_seconds=time.time() - start)

    def _ftp_mkdirs(self, ftp, path: str) -> None:
        parts = path.split("/")
        current = ""
        for part in parts:
            if not part:
                continue
            current = f"{current}/{part}"
            try:
                ftp.mkd(current)
            except Exception:
                pass

    def _backup_webdav(self, backup: CloudBackupSettings, filters: dict) -> BackupResult:
        config = backup.config
        base_url = config.get("url").rstrip("/")
        username = config.get("username")
        password = config.get("password")
        remote_dir = config.get("remote_dir", "/lycandrone")

        files = self._collect_files(filters)
        uploaded = 0
        total_bytes = 0

        for file_path in files:
            rel_path = file_path.relative_to(self._data_dir)
            remote_path = f"{base_url}{remote_dir}/{rel_path}"

            try:
                with open(file_path, "rb") as f:
                    response = requests.put(
                        remote_path,
                        data=f,
                        auth=(username, password),
                        headers={"Content-Type": "application/octet-stream"},
                        timeout=30,
                    )
                response.raise_for_status()
                uploaded += 1
                total_bytes += file_path.stat().st_size
            except Exception as exc:
                LOG.error("WebDAV upload failed for %s: %s", file_path, exc)

        return BackupResult(success=True, files_uploaded=uploaded, bytes_uploaded=total_bytes, duration_seconds=time.time() - start)

    def _collect_files(self, filters: dict) -> list[Path]:
        files = []
        events_only = filters.get("events_only", False)
        max_age_days = filters.get("max_age_days")
        max_size_mb = filters.get("max_size_mb")
        include_patterns = filters.get("include", ["**/*"])
        exclude_patterns = filters.get("exclude", [])

        cutoff_time = None
        if max_age_days:
            cutoff_time = time.time() - (max_age_days * 86400)

        for pattern in include_patterns:
            for file_path in self._data_dir.rglob(pattern.replace("**/", "")):
                if not file_path.is_file():
                    continue

                if any(file_path.match(exc) for exc in exclude_patterns):
                    continue

                if events_only and "recordings" in file_path.parts and "events" not in file_path.parts:
                    continue

                if cutoff_time and file_path.stat().st_mtime < cutoff_time:
                    continue

                if max_size_mb and file_path.stat().st_size > max_size_mb * 1024 * 1024:
                    continue

                files.append(file_path)

        return files


class WebhookManager:
    """Manages outgoing webhooks for events."""

    def __init__(self) -> None:
        self._webhooks: dict[str, WebhookSettings] = {}
        self._lock = threading.Lock()
        self._queue: list[tuple[str, dict]] = []
        self._worker: Optional[threading.Thread] = None
        self._stop = threading.Event()

    def load_webhooks(self, webhooks: dict[str, WebhookSettings]) -> None:
        with self._lock:
            self._webhooks = webhooks

    def add_webhook(self, webhook: WebhookSettings) -> None:
        with self._lock:
            self._webhooks[webhook.id] = webhook

    def remove_webhook(self, webhook_id: str) -> bool:
        with self._lock:
            self._webhooks.pop(webhook_id, None)
        return True

    def start(self) -> None:
        if self._worker:
            return

        self._stop.clear()
        self._worker = threading.Thread(target=self._worker_loop, daemon=True)
        self._worker.start()
        LOG.info("Webhook manager started")

    def stop(self) -> None:
        self._stop.set()
        if self._worker:
            self._worker.join(timeout=5)
        LOG.info("Webhook manager stopped")

    def trigger(self, event_type: str, event_data: dict) -> None:
        with self._lock:
            webhooks = list(self._webhooks.values())

        for webhook in webhooks:
            if not webhook.enabled:
                continue
            if event_type not in webhook.events:
                continue

            payload = {
                "event": event_type,
                "data": event_data,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "webhook": webhook.name,
            }

            self._queue.append((webhook.id, payload))

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            if not self._queue:
                time.sleep(0.5)
                continue

            webhook_id, payload = self._queue.pop(0)

            with self._lock:
                webhook = self._webhooks.get(webhook_id)
            if not webhook:
                continue

            self._deliver(webhook, payload)

    def _deliver(self, webhook: WebhookSettings, payload: dict) -> None:
        retry_policy = webhook.retry_policy or {}
        max_retries = retry_policy.get("max_retries", 3)
        backoff = retry_policy.get("backoff", 2)

        for attempt in range(max_retries + 1):
            try:
                headers = {"Content-Type": "application/json"}
                if webhook.secret:
                    import hmac
                    import hashlib
                    signature = hmac.new(
                        webhook.secret.encode(),
                        str(payload).encode(),
                        hashlib.sha256
                    ).hexdigest()
                    headers["X-Webhook-Signature"] = f"sha256={signature}"

                response = requests.post(
                    webhook.url,
                    json=payload,
                    headers=headers,
                    timeout=10,
                )
                response.raise_for_status()
                LOG.debug("Webhook %s delivered successfully", webhook.name)
                return

            except Exception as exc:
                if attempt < max_retries:
                    wait = backoff ** attempt
                    LOG.warning("Webhook %s delivery failed (attempt %d/%d): %s. Retrying in %ds",
                               webhook.name, attempt + 1, max_retries, exc, wait)
                    time.sleep(wait)
                else:
                    LOG.error("Webhook %s delivery failed after %d retries: %s",
                             webhook.name, max_retries, exc)
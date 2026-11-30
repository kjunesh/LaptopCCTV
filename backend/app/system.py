"""System monitoring, public IP discovery, network URLs and QR codes."""

from __future__ import annotations

import io
import ipaddress
import logging
import os
import platform
import shutil
import socket
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import psutil

from . import __app_name__, __version__
from .config import AppPaths, StartupConfig
from .utils import find_ffmpeg, format_bytes, format_duration, get_lan_ip

LOG = logging.getLogger("laptopcctv.system")

_PUBLIC_IP_ENDPOINTS = (
    ("https://api.ipify.org?format=json", "json"),
    ("https://api64.ipify.org?format=json", "json"),
    ("https://icanhazip.com", "text"),
    ("https://ifconfig.me/ip", "text"),
)


class SystemMonitor:
    def __init__(self, startup: StartupConfig, paths: AppPaths) -> None:
        self.startup = startup
        self.paths = paths
        self.started_wall = time.time()
        self.started_mono = time.monotonic()
        self._lock = threading.RLock()
        self._public_ip = ""
        self._public_ip_at = 0.0
        self._public_ip_error = ""
        self._public_ip_refreshing = False
        self._last_ip_attempt = 0.0
        self._size_cache: dict[str, tuple[float, int]] = {}
        self._net_baseline: Optional[tuple[float, int, int]] = None
        self._net_totals: tuple[int, int] = (0, 0)
        self._process: Optional[psutil.Process] = None
        try:
            self._process = psutil.Process(os.getpid())
            # The first cpu_percent() call only establishes a baseline.
            self._process.cpu_percent(interval=None)
        except Exception:
            self._process = None
        psutil.cpu_percent(interval=None)

    # ------------------------------------------------------------------- basics
    def uptime(self) -> float:
        return max(0.0, time.monotonic() - self.started_mono)

    def cpu_percent(self) -> float:
        try:
            return float(psutil.cpu_percent(interval=None))
        except Exception:
            return 0.0

    def memory(self) -> dict:
        try:
            memory = psutil.virtual_memory()
            return {
                "total": memory.total,
                "used": memory.used,
                "available": memory.available,
                "percent": memory.percent,
                "total_human": format_bytes(memory.total),
                "used_human": format_bytes(memory.used),
                "available_human": format_bytes(memory.available),
            }
        except Exception:
            return {"total": 0, "used": 0, "available": 0, "percent": 0}

    def disk(self, path: Optional[Path] = None) -> dict:
        target = str(path or self.paths.data_dir)
        try:
            usage = shutil.disk_usage(target)
        except OSError:
            usage = shutil.disk_usage(str(self.paths.root))
        percent = round(usage.used / usage.total * 100, 1) if usage.total else 0.0
        return {
            "path": target,
            "total": usage.total,
            "used": usage.used,
            "free": usage.free,
            "percent": percent,
            "total_human": format_bytes(usage.total),
            "used_human": format_bytes(usage.used),
            "free_human": format_bytes(usage.free),
        }

    def network(self) -> dict:
        now = time.monotonic()
        sent = received = 0
        try:
            counters = psutil.net_io_counters()
            sent, received = counters.bytes_sent, counters.bytes_recv
        except Exception:
            pass
        with self._lock:
            baseline = self._net_baseline
            if baseline is None:
                self._net_baseline = (now, sent, received)
                rates = (0.0, 0.0)
            else:
                last_at, last_sent, last_recv = baseline
                elapsed = max(0.001, now - last_at)
                if elapsed > 1.0:
                    rates = (
                        max(0.0, (sent - last_sent) / elapsed),
                        max(0.0, (received - last_recv) / elapsed),
                    )
                    self._net_baseline = (now, sent, received)
                    self._net_totals = (sent, received)
                else:
                    rates = (
                        max(0.0, (sent - last_sent) / elapsed),
                        max(0.0, (received - last_recv) / elapsed),
                    )
            totals = self._net_totals or (sent, received)
        return {
            "bytes_sent": totals[0],
            "bytes_received": totals[1],
            "sent_human": format_bytes(totals[0]),
            "received_human": format_bytes(totals[1]),
            "upload_per_s": round(rates[0], 1),
            "download_per_s": round(rates[1], 1),
            "upload_human": f"{format_bytes(rates[0])}/s",
            "download_human": f"{format_bytes(rates[1])}/s",
        }

    def process(self) -> dict:
        try:
            process = self._process or psutil.Process(os.getpid())
            self._process = process
            with process.oneshot():
                memory = process.memory_info()
                return {
                    "pid": process.pid,
                    "threads": process.num_threads(),
                    "cpu_percent": round(process.cpu_percent(interval=None), 1),
                    "rss": memory.rss,
                    "rss_human": format_bytes(memory.rss),
                    "create_time": process.create_time(),
                }
        except Exception:
            return {"pid": os.getpid()}

    def path_sizes(self) -> dict:
        return {
            "recordings": format_bytes(self._directory_size(self.paths.recordings_dir)),
            "snapshots": format_bytes(self._directory_size(self.paths.snapshots_dir)),
            "logs": format_bytes(self._directory_size(self.paths.logs_dir)),
            "data": format_bytes(self._directory_size(self.paths.data_dir)),
            "database": format_bytes(self._file_size(self.paths.database_file)),
        }

    def _directory_size(self, path: Path) -> int:
        key = str(path)
        now = time.monotonic()
        with self._lock:
            cached = self._size_cache.get(key)
            if cached and now - cached[0] < 60:
                return cached[1]
        total = 0
        try:
            for item in path.rglob("*"):
                if item.is_file():
                    try:
                        total += item.stat().st_size
                    except OSError:
                        pass
        except OSError:
            pass
        with self._lock:
            self._size_cache[key] = (now, total)
        return total

    @staticmethod
    def _file_size(path: Optional[Path]) -> int:
        if path is None:
            return 0
        try:
            return path.stat().st_size
        except OSError:
            return 0

    # --------------------------------------------------------------- public IP
    def public_ip_info(self, refresh: bool = False) -> dict:
        now = time.monotonic()
        if refresh and now - self._last_ip_attempt >= 5:
            self._start_public_ip_refresh()
        with self._lock:
            return {
                "ip": self._public_ip,
                "fetched_at": datetime.fromtimestamp(self._public_ip_at, timezone.utc).isoformat()
                if self._public_ip_at
                else None,
                "age_s": int(time.time() - self._public_ip_at) if self._public_ip_at else None,
                "error": self._public_ip_error,
                "refreshing": self._public_ip_refreshing,
            }

    def _start_public_ip_refresh(self) -> None:
        with self._lock:
            if self._public_ip_refreshing:
                return
            self._public_ip_refreshing = True
        thread = threading.Thread(target=self._refresh_public_ip, name="public-ip", daemon=True)
        thread.start()

    def _refresh_public_ip(self) -> None:
        try:
            self.refresh_public_ip()
        finally:
            with self._lock:
                self._public_ip_refreshing = False

    def refresh_public_ip(self, force: bool = False) -> Optional[str]:
        """Fetch the public IP synchronously (max ~20 seconds)."""

        with self._lock:
            if not force and self._public_ip and time.time() - self._public_ip_at < 300:
                return self._public_ip
            self._last_ip_attempt = time.monotonic()
        import httpx

        errors: list[str] = []
        for url, kind in _PUBLIC_IP_ENDPOINTS:
            try:
                response = httpx.get(
                    url,
                    timeout=5.0,
                    headers={"User-Agent": f"LycandroneServer/{__version__}", "Accept": "application/json, text/plain"},
                    follow_redirects=True,
                )
                if response.status_code != 200:
                    errors.append(f"{url}: HTTP {response.status_code}")
                    continue
                text = response.text.strip()
                if kind == "json":
                    try:
                        text = str(response.json().get("ip", "")).strip()
                    except Exception:
                        errors.append(f"{url}: invalid JSON")
                        continue
                ipaddress.ip_address(text)
                with self._lock:
                    self._public_ip = text
                    self._public_ip_at = time.time()
                    self._public_ip_error = ""
                LOG.info("Public IP resolved: %s", text)
                return text
            except Exception as exc:
                errors.append(f"{url}: {type(exc).__name__}")
        with self._lock:
            self._public_ip_error = "; ".join(errors[-2:]) or "Public IP lookup failed"
        LOG.warning("Public IP lookup failed: %s", self._public_ip_error)
        return self._public_ip or None

    # ------------------------------------------------------------------ network
    def network_info(self, refresh: bool = False) -> dict:
        cfg = self.startup
        scheme = "https" if cfg.tls.enabled else "http"
        lan_ip = get_lan_ip()
        hostname = socket.gethostname()
        port = cfg.port
        local_url = f"http://127.0.0.1:{port}"
        lan_url = f"{scheme}://{lan_ip}:{port}"
        public_info = self.public_ip_info(refresh=refresh)
        public_url = cfg.public_url.rstrip("/") if cfg.public_url else ""
        if not public_url and public_info.get("ip"):
            public_url = f"{scheme}://{public_info['ip']}:{port}"
        return {
            "hostname": hostname,
            "host": cfg.host,
            "port": port,
            "scheme": scheme,
            "lan_ip": lan_ip,
            "lan_url": lan_url,
            "local_url": local_url,
            "public_url": public_url,
            "configured_public_url": cfg.public_url,
            "public_ip": public_info,
            "tls_enabled": cfg.tls.enabled,
            "trust_proxy": cfg.trust_proxy,
            "qr_url": lan_url if lan_ip not in {"127.0.0.1", ""} else local_url,
        }

    # ----------------------------------------------------------------------- QR
    @staticmethod
    def qr_svg(data: str) -> bytes:
        import qrcode
        import qrcode.image.svg

        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=10,
            border=2,
        )
        qr.add_data(data)
        qr.make(fit=True)
        image = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
        buffer = io.BytesIO()
        image.save(buffer)
        return buffer.getvalue()

    # ------------------------------------------------------------------ summary
    def snapshot(self, refresh_public_ip: bool = False) -> dict:
        cfg = self.startup
        network = self.network_info(refresh=refresh_public_ip)
        memory = self.memory()
        disk = self.disk()
        try:
            boot_time = psutil.boot_time()
            system_uptime = max(0.0, time.time() - boot_time)
        except Exception:
            system_uptime = 0.0
        ffmpeg = find_ffmpeg()
        return {
            "app": {
                "name": __app_name__,
                "version": __version__,
                "started_at": datetime.fromtimestamp(self.started_wall, timezone.utc).isoformat(),
                "uptime_s": int(self.uptime()),
                "uptime_human": format_duration(self.uptime()),
                "environment": "service" if os.getenv("LAPTOP_CCTV_SERVICE") == "1" else "console",
            },
            "host": {
                "hostname": socket.gethostname(),
                "os": f"{platform.system()} {platform.release()} ({platform.version()})",
                "platform": platform.platform(),
                "architecture": platform.machine(),
                "python": sys.version.split()[0],
                "processor": platform.processor() or "unknown",
                "system_uptime_s": int(system_uptime),
                "system_uptime_human": format_duration(system_uptime),
                "cpu_count": psutil.cpu_count(logical=True) or 0,
                "cpu_count_physical": psutil.cpu_count(logical=False) or 0,
            },
            "cpu": {"percent": round(self.cpu_percent(), 1), "count": psutil.cpu_count() or 0},
            "memory": memory,
            "disk": disk,
            "network": network,
            "traffic": self.network(),
            "process": self.process(),
            "storage": self.path_sizes(),
            "paths": {
                "root": str(self.paths.root),
                "data": str(self.paths.data_dir),
                "database": str(self.paths.database_file or ""),
                "recordings": str(self.paths.recordings_dir),
                "snapshots": str(self.paths.snapshots_dir),
                "logs": str(self.paths.logs_dir),
                "config": str(self.paths.config_dir),
            },
            "ffmpeg": {
                "available": bool(ffmpeg),
                "path": ffmpeg or "",
                "encoder": "libx264" if ffmpeg else "OpenCV fallback",
            },
        }

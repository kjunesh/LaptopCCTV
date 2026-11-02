"""Shared helpers: logging, time, files, ffmpeg discovery and network info."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from functools import lru_cache
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import urlparse

from .config import AppPaths

LOG = logging.getLogger("laptopcctv.utils")

_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def utcnow() -> datetime:
    """Naive UTC datetimes are stored in SQLite; format them with iso_utc()."""

    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso_utc(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.isoformat(timespec="seconds") + "Z"


def setup_logging(paths: AppPaths, level: str = "INFO") -> None:
    """Configure application logging once, writing a rotating file and console."""

    root = logging.getLogger()
    if getattr(root, "_laptop_cctv_configured", False):
        return

    paths.logs_dir.mkdir(parents=True, exist_ok=True)
    log_file = paths.logs_dir / "app.log"
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)-8s %(name)s [%(threadName)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler = RotatingFileHandler(
        log_file, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.DEBUG)

    handlers: list[logging.Handler] = [file_handler]
    if sys.stdout is not None:
        console = logging.StreamHandler(stream=sys.stdout)
        console.setFormatter(logging.Formatter("%(asctime)s %(levelname)-8s %(message)s", "%H:%M:%S"))
        handlers.append(console)

    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    root.handlers.clear()
    for handler in handlers:
        root.addHandler(handler)

    # Let uvicorn records flow through the root handlers (no duplicate output).
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "watchfiles"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True

    root._laptop_cctv_configured = True  # type: ignore[attr-defined]
    logging.captureWarnings(True)


def format_bytes(value: Optional[float]) -> str:
    if value is None:
        return "0 B"
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{size:.1f} TB"


def format_duration(seconds: Optional[float]) -> str:
    if seconds is None:
        return "0:00"
    seconds = max(0, int(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def tail_lines(path: Path, line_count: int = 500, max_bytes: int = 2 * 1024 * 1024) -> list[str]:
    """Read the tail of a log file without loading the whole file."""

    line_count = max(1, min(int(line_count), 5000))
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            start = max(0, size - max_bytes)
            handle.seek(start)
            data = handle.read()
    except OSError:
        return []
    text = data.decode("utf-8", errors="replace")
    if start := bool(start):
        # Drop a possibly partial first line when we started mid-file.
        first_newline = text.find("\n")
        if first_newline >= 0:
            text = text[first_newline + 1 :]
    return text.splitlines()[-line_count:]


def get_lan_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return str(sock.getsockname()[0])
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"
    finally:
        sock.close()


def is_loopback(ip: str) -> bool:
    import ipaddress

    try:
        return ipaddress.ip_address(ip).is_loopback
    except ValueError:
        return ip in {"localhost", ""}


def client_ip_from_headers(headers: dict[str, str], remote: Optional[str], trust_proxy: bool) -> str:
    if trust_proxy:
        forwarded = headers.get("x-forwarded-for") or headers.get("x-real-ip")
        if forwarded:
            return forwarded.split(",", 1)[0].strip()
    return remote or ""


def parse_camera_source(source: str) -> str | int:
    """Return an OpenCV device index, a network URL, or the simulator token."""

    value = (source or "").strip()
    if value.lower() in {"simulator", "simulated", "demo"}:
        return "simulator"
    if value.isdigit():
        index = int(value)
        if 0 <= index <= 32:
            return index
        raise ValueError("Camera index must be between 0 and 32")
    parsed = urlparse(value)
    if parsed.scheme.lower() not in {"rtsp", "rtsps", "http", "https"}:
        raise ValueError(
            "Camera source must be a device number (0, 1, ...), an RTSP/HTTP URL, or 'simulator'"
        )
    if not parsed.netloc and not parsed.path:
        raise ValueError("Invalid camera URL")
    return value


_CAMERA_NAME_RE = re.compile(r"^[A-Za-z0-9 _.\-()]{1,60}$")


def validate_camera_name(name: str) -> str:
    value = (name or "").strip()
    if not _CAMERA_NAME_RE.fullmatch(value):
        raise ValueError("Camera name must be 1-60 characters (letters, numbers, spaces, . _ - ())")
    return value


@lru_cache(maxsize=1)
def find_ffmpeg() -> Optional[str]:
    """Find an ffmpeg binary with H.264 support.

    The bundled imageio-ffmpeg binary is preferred as a guaranteed fallback on
    fresh Windows machines that do not have ffmpeg on PATH.
    """

    candidates: list[str] = []
    configured = os.getenv("LAPTOP_CCTV_FFMPEG", "").strip()
    if configured:
        candidates.append(configured)
    path_binary = shutil.which("ffmpeg")
    if path_binary:
        candidates.append(path_binary)
    try:
        import imageio_ffmpeg

        candidates.append(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:  # pragma: no cover - dependency is optional at runtime
        pass

    seen: set[str] = set()
    for candidate in candidates:
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        if not Path(candidate).is_file():
            continue
        try:
            result = subprocess.run(
                [candidate, "-hide_banner", "-encoders"],
                capture_output=True,
                text=True,
                timeout=15,
                creationflags=_NO_WINDOW,
            )
            if result.returncode == 0 and "libx264" in (result.stdout or ""):
                LOG.info("Using ffmpeg: %s", candidate)
                return candidate
            LOG.warning("ffmpeg at %s does not provide libx264", candidate)
        except (OSError, subprocess.SubprocessError) as exc:
            LOG.warning("ffmpeg check failed for %s: %s", candidate, exc)
    LOG.warning("No ffmpeg with libx264 found; recordings will use OpenCV's fallback encoder")
    return None


def ffmpeg_command(binary: str, args: Iterable[str]) -> list[str]:
    return [binary, "-hide_banner", "-loglevel", "error", "-y", *args]


def new_process_kwargs() -> dict[str, Any]:
    if os.name == "nt":
        return {"creationflags": _NO_WINDOW}
    return {}


def unique_path(directory: Path, stem: str, suffix: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    candidate = directory / f"{stem}{suffix}"
    counter = 1
    while candidate.exists():
        counter += 1
        candidate = directory / f"{stem}_{counter}{suffix}"
    return candidate


def timestamp_slug(value: Optional[datetime] = None) -> str:
    value = value or utcnow()
    return value.strftime("%Y-%m-%d_%H-%M-%S")


def day_folder(base: Path, value: Optional[datetime] = None) -> Path:
    value = value or utcnow()
    folder = base / value.strftime("%Y-%m-%d")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def stage_environment() -> str:
    return "service" if os.getenv("LAPTOP_CCTV_SERVICE") == "1" else "console"


def wait_for_exit(seconds: float) -> None:
    """Sleep helper used by threads that need interruptible waits."""

    time.sleep(max(0.0, seconds))

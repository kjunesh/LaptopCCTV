"""Camera source abstraction layer for Lycandrone v3.

Supports multiple camera types: local (DirectShow/MSMF), IP (ONVIF/RTSP/HTTP),
virtual (simulator), and composite cameras.
"""

from __future__ import annotations

import abc
import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlparse

import cv2
import numpy as np

try:
    import psutil
except ImportError:  # pragma: no cover - psutil is part of the runtime bundle
    psutil = None

from .motion import MotionDetector, MotionResult
from .night_vision import NightVisionProcessor
from .settings_store import CameraSettings, MotionSettings
from .utils import format_bytes, get_lan_ip, parse_camera_source

LOG = logging.getLogger("laptopcctv.camera_sources")

_METRICS_HISTORY = 60
_ERROR_HISTORY = 20


def _redact_url(url: str) -> str:
    """Hide credentials before a stream URL reaches logs or the UI."""

    try:
        parsed = urlparse(str(url or ""))
    except ValueError:
        return str(url or "")
    if not parsed.netloc or "@" not in parsed.netloc:
        return str(url or "")
    host = parsed.netloc.rsplit("@", 1)[-1]
    return parsed._replace(netloc=f"***@{host}").geturl()


class CameraType(Enum):
    LOCAL = "local"
    IP = "ip"
    VIRTUAL = "virtual"
    COMPOSITE = "composite"


class CameraBackend(Enum):
    AUTO = "auto"
    DSHOW = "dshow"
    MSMF = "msmf"
    ANY = "any"
    RTSP = "rtsp"
    HTTP = "http"
    ONVIF = "onvif"


@dataclass(frozen=True)
class CameraInfo:
    id: str
    name: str
    type: CameraType
    source: str
    backend: CameraBackend
    enabled: bool = True
    width: int = 1280
    height: int = 720
    fps: int = 15
    metadata: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "type": self.type.value,
            "source": self.source,
            "backend": self.backend.value,
            "enabled": self.enabled,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "metadata": self.metadata,
        }


@dataclass(frozen=True)
class StreamFrame:
    camera_id: str
    camera_name: str
    profile: str
    jpeg: bytes
    frame_id: int
    timestamp: float
    width: int
    height: int
    camera_index: int = 0


class CameraSource(abc.ABC):
    """Abstract base class for all camera sources."""

    def __init__(
        self,
        info: CameraInfo,
        settings: CameraSettings,
        motion_settings: MotionSettings,
        *,
        camera_index: int = 0,
    ) -> None:
        self.info = info
        self._settings = settings
        self._motion_settings = motion_settings
        self._camera_index = camera_index
        self._excluded_sources: set[int] = set()
        self._lock = threading.RLock()
        self._frame_condition = threading.Condition(self._lock)
        self._motion = MotionDetector(motion_settings)
        self._night_vision = NightVisionProcessor()
        self._stop = threading.Event()
        self._restart = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._latest_frame: Optional[np.ndarray] = None
        self._latest_ts = 0.0
        self._frame_id = 0
        self._stream_frames: dict[str, StreamFrame] = {}
        self._online = False
        self._error = "Camera starting"
        self._last_error_logged = ""
        self._motion_result = MotionResult()
        self._recorder: Optional[Any] = None
        self._on_video: Optional[Callable[[StreamFrame], None]] = None
        self._started_at = time.monotonic()
        self._opened_at = 0.0
        self._reconnects = 0
        self._frames_read = 0
        self._last_frame_ts = 0.0
        self._actual_fps = 0.0
        self._last_jpeg_ts: dict[str, float] = {"hi": 0.0, "lo": 0.0}
        self._last_motion_check = 0.0
        self._privacy_masks: list[np.ndarray] = []

        # Resource accounting.  Cameras run as threads inside the service
        # process, so CPU is sampled from the capture thread itself while the
        # memory figure is the live buffer footprint owned by this camera.
        self._metrics_lock = threading.Lock()
        self._cpu_percent = 0.0
        self._cpu_sample_at = 0.0
        self._cpu_sample_seconds = 0.0
        self._memory_bytes = 0
        self._peak_memory_bytes = 0
        self._last_metrics_at = 0.0
        self._metrics_history: deque[dict] = deque(maxlen=_METRICS_HISTORY)

        # Error bookkeeping used by the status/API layer and the log
        # rate-limiter.  Counters are cumulative for the camera lifetime.
        self._error_count = 0
        self._last_error_at: Optional[float] = None
        self._error_history: deque[dict] = deque(maxlen=_ERROR_HISTORY)
        self._last_error_history_at = 0.0
        self._open_failures = 0

    @abc.abstractmethod
    def _open_capture(self) -> bool:
        """Open the capture device/stream. Return True on success."""
        ...

    @abc.abstractmethod
    def _read_frame(self) -> tuple[bool, Optional[np.ndarray]]:
        """Read a single frame. Return (ok, frame)."""
        ...

    @abc.abstractmethod
    def _close_capture(self) -> None:
        """Close the capture device/stream."""
        ...

    @abc.abstractmethod
    def _get_backend_name(self) -> str:
        """Return human-readable backend name."""
        ...

    def attach(
        self,
        recorder: Any = None,
        on_video: Optional[Callable[[StreamFrame], None]] = None,
    ) -> None:
        self._recorder = recorder
        self._on_video = on_video

    def set_privacy_zones(self, zones: list[dict]) -> None:
        """Set privacy zones as polygons. Each zone: {'points': [[x,y],...], 'type': 'blur'|'black'}."""
        with self._lock:
            self._privacy_masks = []
            for zone in zones:
                if zone.get("type") == "blur":
                    pass  # Blur masks applied at encode time
                points = np.array(zone["points"], dtype=np.int32)
                mask = np.zeros((self._settings.height, self._settings.width), dtype=np.uint8)
                cv2.fillPoly(mask, [points], 255)
                self._privacy_masks.append((mask, zone.get("type", "black")))

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=f"camera-{self.info.id}", daemon=True)
        self._thread.start()
        LOG.info("Camera %s capture thread started", self.info.id)

    def stop(self) -> None:
        self._stop.set()
        with self._frame_condition:
            self._frame_condition.notify_all()
        thread = self._thread
        if thread and thread.is_alive():
            try:
                thread.join(timeout=5)
            except Exception:
                LOG.debug("Camera %s thread join failed", self.info.id, exc_info=True)
        try:
            self._close_capture()
        except Exception:
            LOG.exception("Camera %s failed to release capture during stop", self.info.id)
        self._night_vision.reset()
        self._thread = None
        LOG.info("Camera %s capture thread stopped", self.info.id)

    def reconfigure(self, camera: CameraSettings, motion: Optional[MotionSettings] = None) -> None:
        with self._lock:
            self._settings = camera
            if motion is not None:
                self._motion_settings = motion
                self._motion.reconfigure(motion)
            self._night_vision.reset()
        self._restart.set()
        with self._frame_condition:
            self._frame_condition.notify_all()

    def reconfigure_motion(self, motion: MotionSettings) -> None:
        """Update motion settings without restarting the capture pipeline."""

        with self._lock:
            self._motion_settings = motion
            self._motion.reconfigure(motion)

    def set_camera_index(self, index: int) -> None:
        """Update the wire-protocol index after the camera list changes."""

        with self._lock:
            self._camera_index = int(index)

    def update_info(self, info: CameraInfo) -> None:
        """Replace the immutable camera descriptor after a settings change."""

        with self._lock:
            self.info = info

    def set_excluded_sources(self, sources: set[int]) -> None:
        """Device indexes already used by other cameras, skipped on fallback."""

        with self._lock:
            self._excluded_sources = set(sources)

    def restart(self) -> None:
        self._restart.set()
        with self._frame_condition:
            self._frame_condition.notify_all()

    @property
    def settings(self) -> CameraSettings:
        with self._lock:
            return self._settings

    @property
    def motion_settings(self) -> Optional[MotionSettings]:
        with self._lock:
            return self._motion_settings

    @property
    def camera_id(self) -> str:
        return self.info.id

    @property
    def running(self) -> bool:
        thread = self._thread
        return bool(thread is not None and thread.is_alive())

    def wait_jpeg(self, profile: str, last_id: int, timeout: float = 10.0) -> Optional[StreamFrame]:
        with self._frame_condition:
            deadline = time.monotonic() + timeout
            while not self._stop.is_set():
                frame = self._stream_frames.get(profile)
                if frame is not None and frame.frame_id != last_id:
                    return frame
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._frame_condition.wait(min(remaining, 1.0))
        return None

    def snapshot_jpeg(self, quality: int = 90, max_width: Optional[int] = None) -> Optional[bytes]:
        with self._lock:
            frame = self._latest_frame
            if frame is None:
                return None
            frame = frame.copy()
        if max_width and frame.shape[1] > max_width:
            scale = max_width / float(frame.shape[1])
            frame = cv2.resize(
                frame,
                (max_width - max_width % 2, max(2, int(frame.shape[0] * scale))),
                interpolation=cv2.INTER_AREA,
            )
        ok, buffer = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), max(40, min(95, quality))])
        return bytes(buffer) if ok else None

    def current_frame(self) -> Optional[np.ndarray]:
        with self._lock:
            return None if self._latest_frame is None else self._latest_frame.copy()

    def status(self) -> dict:
        now = time.monotonic()
        resources = self._sample_resources(now)
        with self._lock:
            online = self._online
            age = now - self._last_frame_ts if self._last_frame_ts else None
            recorder_status = self._recorder.status() if self._recorder else None
            audio_status = self._recorder.audio_status() if self._recorder else None
            return {
                "camera_id": self.info.id,
                "camera_index": self._camera_index,
                "running": self.running,
                "online": online,
                "enabled": self.info.enabled,
                "name": self.info.name,
                "source": self.info.source,
                "type": self.info.type.value,
                "backend": self.info.backend.value,
                "width": self._settings.width,
                "height": self._settings.height,
                "fps_target": self._settings.fps,
                "fps": round(self._actual_fps, 1) if hasattr(self, "_actual_fps") else 0.0,
                "last_frame_age_s": round(age, 2) if age is not None else None,
                "frames_read": self._frames_read,
                "reconnects": self._reconnects,
                "error": self._error,
                "uptime_s": int(now - self._started_at),
                "opened_at": self._opened_at,
                "motion": self._motion.status,
                "night_vision": self._night_vision.status(
                    enabled=self._settings.night_vision_enabled,
                    mode=self._settings.night_vision_mode,
                    threshold=self._settings.night_vision_threshold,
                ),
                "recording": recorder_status,
                "audio": audio_status,
                "resources": resources,
                "errors": {
                    "count": self._error_count,
                    "last_at": self._last_error_at,
                    "last_message": self._error,
                    "history": list(self._error_history),
                },
            }

    def metrics_history(self) -> list[dict]:
        """Return the recent CPU/memory samples collected by status calls."""

        with self._lock:
            return list(self._metrics_history)

    def _sample_resources(self, now: float) -> dict:
        """Sample this camera's capture-thread CPU and live buffer memory.

        Windows exposes per-thread CPU time through psutil.  The memory value
        is the estimated size of the frame/JPEG buffers owned by the camera,
        because threads in one process do not have isolated memory accounting.
        """

        with self._metrics_lock:
            if now - self._last_metrics_at >= 1.0:
                self._last_metrics_at = now
                cpu = self._sample_thread_cpu(now)
                with self._lock:
                    self._cpu_percent = cpu
                    memory = self._memory_bytes
                    self._peak_memory_bytes = max(self._peak_memory_bytes, memory)
                    peak = self._peak_memory_bytes
                    self._metrics_history.append({
                        "at": time.time(),
                        "cpu_percent": round(cpu, 1),
                        "memory_bytes": memory,
                    })
            else:
                with self._lock:
                    cpu = self._cpu_percent
                    memory = self._memory_bytes
                    peak = self._peak_memory_bytes
        thread = self._thread
        return {
            "cpu_percent": round(cpu, 1),
            "memory_bytes": memory,
            "memory_human": format_bytes(memory),
            "peak_memory_bytes": peak,
            "peak_memory_human": format_bytes(peak),
            "memory_scope": "estimated camera buffers",
            "thread_id": thread.ident if thread is not None else None,
            "thread_alive": bool(thread is not None and thread.is_alive()),
            "samples": len(self._metrics_history),
        }

    def _sample_thread_cpu(self, now: float) -> float:
        if psutil is None:
            return 0.0
        thread = self._thread
        ident = thread.ident if thread is not None else None
        if ident is None or not thread.is_alive():
            return 0.0
        try:
            # psutil returns OS thread identifiers; on Windows these match
            # threading.Thread.ident for the same thread.
            cpu_seconds = None
            for info in psutil.Process().threads():
                if info.id == ident:
                    cpu_seconds = float(info.user_time) + float(info.system_time)
                    break
            if cpu_seconds is None:
                return self._cpu_percent
            if self._cpu_sample_at <= 0.0:
                self._cpu_sample_at = now
                self._cpu_sample_seconds = cpu_seconds
                return 0.0
            elapsed = max(1e-3, now - self._cpu_sample_at)
            used = max(0.0, cpu_seconds - self._cpu_sample_seconds)
            self._cpu_sample_at = now
            self._cpu_sample_seconds = cpu_seconds
            ceiling = 100.0 * max(1, psutil.cpu_count(logical=True) or 1)
            return min(ceiling, used / elapsed * 100.0)
        except Exception:
            LOG.debug("Camera %s CPU sampling failed", self.info.id, exc_info=True)
            return self._cpu_percent

    def _run(self) -> None:
        consecutive_failures = 0
        self._actual_fps = 0.0
        self._last_frame_ts = 0.0
        LOG.info("Camera %s capture loop started", self.info.id)

        while not self._stop.is_set():
            if self._restart.is_set():
                self._restart.clear()
                try:
                    self._close_capture()
                except Exception:
                    LOG.exception("Camera %s failed to close for reconfiguration", self.info.id)
                self._online = False
                self._error = "Applying camera settings"
                consecutive_failures = 0

            try:
                capture_open = self._is_capture_open()
            except Exception as exc:
                LOG.exception("Camera %s capture state check failed", self.info.id)
                self._set_error(f"Capture state check failed: {exc}", exc=exc)
                capture_open = False

            if not capture_open:
                try:
                    opened = self._open_capture()
                except Exception as exc:
                    self._set_error(f"Camera open failed: {exc}", exc=exc)
                    opened = False
                if not opened:
                    self._online = False
                    self._open_failures += 1
                    delay = min(30.0, 5.0 * (2 ** min(self._open_failures - 1, 3)))
                    LOG.warning(
                        "Camera %s could not be opened (attempt %s); retrying in %.0fs",
                        self.info.id,
                        self._open_failures,
                        delay,
                    )
                    self._stop.wait(delay)
                    continue
                self._open_failures = 0

            started = time.monotonic()
            try:
                ok, frame = self._read_frame()
            except Exception as exc:
                ok, frame = False, None
                self._set_error(
                    f"Camera read failed: {type(exc).__name__}: {exc}",
                    exc=exc,
                )
            if not ok or frame is None:
                consecutive_failures += 1
                self._online = False
                if consecutive_failures >= 15:
                    self._set_error("Camera stopped returning frames; reconnecting")
                    try:
                        self._close_capture()
                    except Exception:
                        LOG.exception("Camera %s failed to close after read failures", self.info.id)
                    self._reconnects += 1
                    self._stop.wait(2.0)
                else:
                    self._stop.wait(0.15)
                continue
            consecutive_failures = 0

            now = time.monotonic()
            if self._last_frame_ts:
                instant = 1.0 / max(1e-6, now - self._last_frame_ts)
                self._actual_fps = instant if self._actual_fps <= 0 else self._actual_fps * 0.9 + instant * 0.1
            self._last_frame_ts = now
            self._frames_read += 1

            try:
                self._process_frame(frame, now, started)
            except Exception as exc:
                LOG.exception("Frame processing failed for camera %s", self.info.id)
                self._set_error(f"Frame processing failed: {exc}", exc=exc)

            if not self._online:
                self._online = True
                self._clear_error()
                self._opened_at = now
                LOG.info("Camera %s is online", self.info.id)

            target = 1.0 / max(1, self._settings.fps)
            elapsed = time.monotonic() - started
            if elapsed < target:
                self._stop.wait(target - elapsed)

        try:
            self._close_capture()
        except Exception:
            LOG.exception("Camera %s failed to close on shutdown", self.info.id)
        LOG.info("Camera %s capture loop stopped", self.info.id)

    @abc.abstractmethod
    def _is_capture_open(self) -> bool:
        """Check if capture is currently open."""
        ...

    def _process_frame(
        self,
        frame: np.ndarray,
        now: float,
        capture_started: float,
    ) -> None:
        settings = self._settings

        brightness = int(getattr(settings, "brightness", 100) or 100)
        if brightness != 100:
            frame = cv2.convertScaleAbs(frame, alpha=brightness / 100.0, beta=0)

        if not self._online:
            self._night_vision.reset()
        frame = self._night_vision.process(
            frame,
            enabled=bool(getattr(settings, "night_vision_enabled", False)),
            mode=getattr(settings, "night_vision_mode", "auto"),
            strength=int(getattr(settings, "night_vision_strength", 70) or 0),
            threshold=int(getattr(settings, "night_vision_threshold", 50) or 0),
        )

        height, width = frame.shape[:2]
        if width % 2 or height % 2:
            frame = frame[: height - (height % 2), : width - (width % 2)]
            height, width = frame.shape[:2]

        with self._lock:
            self._latest_frame = frame
            self._latest_ts = now
            self._frame_id += 1
            frame_id = self._frame_id
            self._actual_width = width
            self._actual_height = height

        if self._recorder is not None and now - self._last_motion_check >= 0.1:
            motion = self._motion.update(frame, now)
            self._motion_result = motion
            self._last_motion_check = now
        else:
            motion = self._motion_result

        hi_jpeg: Optional[bytes] = None
        hi_frame: Optional[StreamFrame] = None
        hi_interval = 1.0 / max(1, settings.stream_fps)
        with self._lock:
            last_hi = self._last_jpeg_ts["hi"]
        if now - last_hi >= hi_interval:
            hi_jpeg = self._encode(frame, settings.jpeg_quality)
            if hi_jpeg:
                hi_frame = StreamFrame(
                    self.info.id,
                    self.info.name,
                    "hi",
                    hi_jpeg,
                    frame_id,
                    now,
                    width,
                    height,
                    self._camera_index,
                )
                self._publish_stream(hi_frame)

        low_interval = 1.0 / max(1, settings.low_stream_fps)
        with self._lock:
            last_lo = self._last_jpeg_ts["lo"]
        if now - last_lo >= low_interval:
            low_frame = self._resize_for_low(frame, settings)
            low_jpeg = self._encode(low_frame, settings.low_stream_quality)
            if low_jpeg:
                self._publish_stream(
                    StreamFrame(
                        self.info.id,
                        self.info.name,
                        "lo",
                        low_jpeg,
                        frame_id,
                        now,
                        low_frame.shape[1],
                        low_frame.shape[0],
                        self._camera_index,
                    )
                )

        self._update_memory_estimate(frame)

        if self._recorder is not None:
            try:
                self._recorder.process(
                    frame=frame,
                    now=now,
                    wall_time=time.time(),
                    motion=motion,
                    hi_jpeg=hi_jpeg,
                    camera_name=settings.name,
                    resolution=(width, height),
                    fps=settings.fps,
                    camera_id=self.info.id,
                )
            except Exception:
                LOG.exception("Recorder frame processing failed for camera %s", self.info.id)

        with self._frame_condition:
            self._frame_condition.notify_all()

    def _publish_stream(self, frame: StreamFrame) -> None:
        with self._lock:
            self._stream_frames[frame.profile] = frame
            self._last_jpeg_ts[frame.profile] = frame.timestamp
        callback = self._on_video
        if callback is not None:
            try:
                callback(frame)
            except Exception:
                LOG.debug("Live video publisher failed for camera %s", self.info.id, exc_info=True)

    @staticmethod
    def _encode(frame: np.ndarray, quality: int) -> Optional[bytes]:
        ok, buffer = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
        return bytes(buffer) if ok else None

    @staticmethod
    def _resize_for_low(frame: np.ndarray, settings: CameraSettings) -> np.ndarray:
        width = frame.shape[1]
        target = min(settings.low_stream_width, width)
        if target >= width:
            return frame
        scale = target / float(width)
        height = max(2, int(frame.shape[0] * scale))
        return cv2.resize(frame, (target - target % 2, height - height % 2), interpolation=cv2.INTER_AREA)

    def _set_error(
        self,
        message: str,
        *,
        exc: Optional[BaseException] = None,
    ) -> None:
        """Record a camera error without flooding the log with duplicates."""

        now_mono = time.monotonic()
        now_wall = time.time()
        with self._lock:
            self._error = message
            self._error_count += 1
            self._last_error_at = now_wall
            changed = message != self._last_error_logged
            if changed or now_mono - self._last_error_history_at >= 60.0:
                self._error_history.append({
                    "at": now_wall,
                    "message": message,
                    "type": type(exc).__name__ if exc is not None else "",
                })
                self._last_error_history_at = now_mono
            if changed:
                self._last_error_logged = message
        if changed:
            if exc is not None:
                LOG.error("Camera %s: %s", self.info.id, message, exc_info=exc)
            else:
                LOG.error("Camera %s: %s", self.info.id, message)

    def _clear_error(self) -> None:
        with self._lock:
            self._error = ""
            self._last_error_logged = ""

    def _update_memory_estimate(self, frame: np.ndarray) -> None:
        """Track the live frame/JPEG buffers owned by this camera."""

        buffer_bytes = int(getattr(frame, "nbytes", 0))
        with self._lock:
            buffer_bytes += sum(len(stream.jpeg) for stream in self._stream_frames.values())
            masks = list(self._privacy_masks)
            background = getattr(self, "_sim_background", None)
        for item in masks:
            mask = item[0] if isinstance(item, tuple) else item
            buffer_bytes += int(getattr(mask, "nbytes", 0))
        if background is not None:
            buffer_bytes += int(getattr(background, "nbytes", 0))
        with self._lock:
            self._memory_bytes = buffer_bytes
            self._peak_memory_bytes = max(self._peak_memory_bytes, buffer_bytes)

    def lan_url_hint(self, port: int) -> str:
        return f"http://{get_lan_ip()}:{port}"


class LocalCameraSource(CameraSource):
    """Local webcam via DirectShow/MSMF."""

    def __init__(
        self,
        info: CameraInfo,
        settings: CameraSettings,
        motion_settings: MotionSettings,
        *,
        camera_index: int = 0,
    ) -> None:
        super().__init__(info, settings, motion_settings, camera_index=camera_index)
        self._capture: Optional[cv2.VideoCapture] = None
        self._simulated = False
        self._active_source = settings.source
        self._fallback_active = False
        self._sim_background: Optional[np.ndarray] = None
        self._sim_started = 0.0

    def _is_capture_open(self) -> bool:
        return self._capture is not None and self._capture.isOpened()

    def _get_backend_name(self) -> str:
        if self._simulated:
            return "simulator"
        if self._capture is None:
            return "closed"
        backend = int(self._capture.get(cv2.CAP_PROP_BACKEND))
        if backend == getattr(cv2, "CAP_DSHOW", -1):
            return "dshow"
        if backend == getattr(cv2, "CAP_MSMF", -1):
            return "msmf"
        return str(backend)

    def _open_capture(self) -> bool:
        try:
            source = parse_camera_source(self._settings.source)
        except ValueError as exc:
            self._set_error(str(exc))
            return False

        if source == "simulator":
            self._simulated = True
            self._capture = None
            self._active_source = "simulator"
            self._fallback_active = False
            self._actual_width = self._settings.width
            self._actual_height = self._settings.height
            self._error = ""
            self._motion.reset()
            self._sim_started = time.monotonic()
            LOG.info("Camera %s simulator started at %sx%s", self.info.id, self._settings.width, self._settings.height)
            return True

        self._simulated = False
        self._fallback_active = False
        self._active_source = str(source)

        try:
            cap, backend, test = self._open_device(source, self._settings)
        except Exception as exc:
            self._set_error(f"Camera {self._settings.source!r} unavailable: {exc}")
            cap = None
        else:
            self._install_capture(cap, test, self._settings, backend, str(source), fallback=False)
            return True

        if isinstance(source, int) and self._settings.auto_fallback:
            from .camera_devices import available_camera_indices

            candidates = [
                index
                for index in available_camera_indices(self._settings.backend)
                if index != source and index not in self._excluded_sources
            ]
            for index in candidates:
                try:
                    cap, backend, test = self._open_device(index, self._settings, backend_only=True)
                except Exception:
                    continue
                self._install_capture(cap, test, self._settings, backend, str(index), fallback=True)
                LOG.warning(
                    "Camera %s configured source %r unavailable; using camera %s instead",
                    self.info.id,
                    self._settings.source,
                    index,
                )
                return True

        hint = (
            "Check that the camera is connected, not used by another app, and that "
            "Windows Settings > Privacy > Camera allows desktop apps to use it. "
            "Use Detect cameras in Settings to see the current device numbers."
        )
        self._set_error(f"Could not open camera source {self._settings.source!r}. {hint}")
        return False

    def _open_device(
        self,
        source: str | int,
        settings: CameraSettings,
        *,
        backend_only: bool = False,
    ) -> tuple[cv2.VideoCapture, Optional[int], np.ndarray]:
        last_exc: Optional[Exception] = None
        candidates = self._backend_candidates(settings, isinstance(source, int))
        if backend_only:
            candidates = candidates[:1]
        for backend in candidates:
            cap = None
            try:
                if backend is None:
                    cap = cv2.VideoCapture(source)
                else:
                    cap = cv2.VideoCapture(source, backend)
                if not cap.isOpened():
                    raise RuntimeError("device did not open")
                if settings.fourcc:
                    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*settings.fourcc))
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, settings.width)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, settings.height)
                cap.set(cv2.CAP_PROP_FPS, settings.fps)
                try:
                    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                except Exception:
                    pass
                if isinstance(source, str):
                    try:
                        cap.set(cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000)
                        cap.set(cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000)
                    except Exception:
                        pass
                for _ in range(3):
                    ok, test = cap.read()
                    if ok and test is not None:
                        return cap, backend, test
                    time.sleep(0.1)
                raise RuntimeError("no frames received")
            except Exception as exc:
                last_exc = exc
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:
                        pass
        raise RuntimeError(str(last_exc) if last_exc else "unavailable")

    def _install_capture(
        self,
        cap: cv2.VideoCapture,
        test: np.ndarray,
        settings: CameraSettings,
        backend: Optional[int],
        active_source: str,
        *,
        fallback: bool,
    ) -> None:
        actual_width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or test.shape[1])
        actual_height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or test.shape[0])
        with self._lock:
            self._capture = cap
            self._active_source = active_source
            self._fallback_active = fallback
            self._actual_width = actual_width
            self._actual_height = actual_height
            self._error = ""
            self._last_error_logged = ""
        self._motion.reset()
        LOG.info(
            "Camera %s opened: %s (%sx%s requested %sx%s, backend %s%s)",
            self.info.id,
            active_source,
            actual_width,
            actual_height,
            settings.width,
            settings.height,
            self._backend_name(backend),
            ", automatic fallback" if fallback else "",
        )

    def _read_frame(self) -> tuple[bool, Optional[np.ndarray]]:
        if self._simulated:
            return True, self._sim_frame(self._settings, time.monotonic() - self._sim_started)
        assert self._capture is not None
        ok, frame = self._capture.read()
        return bool(ok), frame

    def _close_capture(self) -> None:
        with self._lock:
            cap = self._capture
            self._capture = None
            self._simulated = False
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass
        self._online = False

    @staticmethod
    def _backend_candidates(settings: CameraSettings, is_device: bool) -> list[Optional[int]]:
        mapping = {
            "dshow": getattr(cv2, "CAP_DSHOW", 700),
            "msmf": getattr(cv2, "CAP_MSMF", 1400),
            "any": cv2.CAP_ANY,
        }
        if settings.backend in mapping:
            return [mapping[settings.backend]]
        if not is_device:
            return [None]
        if hasattr(cv2, "CAP_DSHOW"):
            return [cv2.CAP_DSHOW, cv2.CAP_MSMF, cv2.CAP_ANY]
        return [cv2.CAP_ANY]

    @staticmethod
    def _backend_name(backend: Optional[int]) -> str:
        if backend is None:
            return "auto"
        if backend == getattr(cv2, "CAP_DSHOW", -1):
            return "dshow"
        if backend == getattr(cv2, "CAP_MSMF", -1):
            return "msmf"
        return str(backend)

    def _sim_frame(self, settings: CameraSettings, elapsed: float) -> np.ndarray:
        width, height = settings.width, settings.height
        if self._sim_background is None or self._sim_background.shape[:2] != (height, width):
            self._sim_background = self._build_sim_background(width, height)
        frame = self._sim_background.copy()
        stamp = datetime.now().strftime("%Y-%m-%d  %H:%M:%S")
        scale = max(0.55, width / 2600.0)
        cv2.putText(
            frame,
            stamp,
            (int(width * 0.03), int(height * 0.955)),
            cv2.FONT_HERSHEY_SIMPLEX,
            scale,
            (235, 240, 240),
            max(1, int(width / 900)),
            cv2.LINE_AA,
        )
        cv2.putText(
            frame,
            f"SIMULATED: {self.info.name}",
            (int(width * 0.62), int(height * 0.07)),
            cv2.FONT_HERSHEY_SIMPLEX,
            scale * 0.75,
            (150, 200, 120),
            max(1, int(width / 1100)),
            cv2.LINE_AA,
        )
        phase = elapsed % 18.0
        if 5.0 <= phase <= 10.0:
            progress = (phase - 5.0) / 5.0
            x = int(-width * 0.12 + progress * width * 1.24)
            body_w = int(width * 0.07)
            body_h = int(height * 0.25)
            y = int(height * 0.56)
            colour = (48, 70, 190)
            cv2.rectangle(frame, (x, y), (x + body_w, y + body_h), colour, -1)
            head_r = int(width * 0.025)
            cv2.circle(frame, (x + body_w // 2, y - head_r), head_r, (115, 150, 185), -1)
            cv2.rectangle(frame, (x + body_w // 4, y + body_h), (x + body_w // 4 + body_w // 5, y + body_h + int(height * 0.11)), (35, 35, 40), -1)
            cv2.rectangle(frame, (x + body_w // 2, y + body_h), (x + body_w // 2 + body_w // 5, y + body_h + int(height * 0.11)), (35, 35, 40), -1)
        return frame

    @staticmethod
    def _build_sim_background(width: int, height: int) -> np.ndarray:
        top = np.array([34, 28, 24], dtype=np.float32)
        bottom = np.array([58, 50, 44], dtype=np.float32)
        gradient = np.linspace(0, 1, height, dtype=np.float32)[:, None, None]
        frame = (top * (1 - gradient) + bottom * gradient).astype(np.uint8)
        frame = np.repeat(frame, width, axis=1)
        floor_y = int(height * 0.74)
        frame[floor_y:] = (42, 40, 38)
        for index in range(1, 8):
            x = int(width * index / 8)
            cv2.line(
                frame,
                (x, floor_y),
                (int(width * 0.5 + (x - width * 0.5) * 1.7), height),
                (50, 48, 46),
                1,
            )
        x1, y1 = int(width * 0.06), int(height * 0.14)
        x2, y2 = int(width * 0.37), int(height * 0.5)
        cv2.rectangle(frame, (x1, y1), (x2, y2), (128, 142, 153), -1)
        for offset in range(int(height * 0.06), y2 - y1, int(height * 0.055)):
            cv2.line(frame, (x1, y1 + offset), (x2, y1 + offset), (95, 108, 118), max(1, height // 240))
        cv2.rectangle(frame, (x1, y1), (x2, y2), (36, 38, 40), max(1, height // 180))
        cx = (x1 + x2) // 2
        cy = (y1 + y2) // 2
        cv2.line(frame, (cx, y1), (cx, y2), (36, 38, 40), max(1, height // 240))
        cv2.line(frame, (x1, cy), (x2, cy), (36, 38, 40), max(1, height // 180))
        pot_x = int(width * 0.82)
        pot_y = int(height * 0.68)
        cv2.rectangle(frame, (pot_x, pot_y), (pot_x + int(width * 0.07), int(height * 0.8)), (52, 62, 72), -1)
        cv2.ellipse(frame, (pot_x + int(width * 0.035), pot_y - int(height * 0.03)), (int(width * 0.06), int(height * 0.08)), 0, 0, 360, (40, 80, 45), -1)
        grain = np.random.default_rng(7).integers(-5, 6, (height, width, 1), dtype=np.int16)
        frame = np.clip(frame.astype(np.int16) + grain, 0, 255).astype(np.uint8)
        return frame


class IPCameraSource(CameraSource):
    """IP camera via RTSP/HTTP/ONVIF."""

    def __init__(
        self,
        info: CameraInfo,
        settings: CameraSettings,
        motion_settings: MotionSettings,
        *,
        camera_index: int = 0,
    ) -> None:
        super().__init__(info, settings, motion_settings, camera_index=camera_index)
        self._capture: Optional[cv2.VideoCapture] = None
        self._rtsp_url = settings.source
        self._onvif_config: dict = dict(getattr(settings, "onvif_config", None) or {})
        self._resolved_url: Optional[str] = None
        self._onvif_attempted = 0.0
        self._reconnect_delay = 5.0
        self._last_reconnect = 0.0
        self._tcp_transport = True
        self._buffer_size = 1
        self._timeout_ms = 5000

    def _stream_url(self) -> str:
        """Resolve the ONVIF profile to an RTSP URI once, then reuse it."""

        if self._resolved_url:
            return self._resolved_url
        if not self._onvif_config:
            return self._rtsp_url
        now = time.monotonic()
        if now - self._onvif_attempted < 60.0:
            return self._rtsp_url
        self._onvif_attempted = now
        from .onvif import resolve_stream_uri

        try:
            uri = resolve_stream_uri(self._onvif_config)
        except Exception as exc:  # noqa: BLE001 - fall back to the stored URL
            LOG.warning("ONVIF stream resolution failed for %s: %s", self.info.id, exc)
            return self._rtsp_url
        if uri:
            self._resolved_url = uri
            LOG.info("IP Camera %s resolved ONVIF profile to %s", self.info.id, _redact_url(uri))
        return self._resolved_url or self._rtsp_url

    def _is_capture_open(self) -> bool:
        return self._capture is not None and self._capture.isOpened()

    def _get_backend_name(self) -> str:
        parsed = urlparse(self._rtsp_url)
        if parsed.scheme in ("rtsp", "rtsps"):
            return "rtsp"
        if parsed.scheme in ("http", "https"):
            return "http"
        return "ip"

    def _open_capture(self) -> bool:
        cap = None
        url = self._stream_url()
        try:
            if not url:
                self._set_error("No RTSP/HTTP URL configured")
                return False

            cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
            if not cap.isOpened():
                raise RuntimeError("Failed to open RTSP stream")

            if self._settings.fourcc:
                cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*self._settings.fourcc))
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, self._settings.width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self._settings.height)
            cap.set(cv2.CAP_PROP_FPS, self._settings.fps)
            try:
                cap.set(cv2.CAP_PROP_BUFFERSIZE, self._buffer_size)
            except Exception:
                pass
            try:
                cap.set(cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, self._timeout_ms)
                cap.set(cv2.CAP_PROP_READ_TIMEOUT_MSEC, self._timeout_ms)
            except Exception:
                pass

            for _ in range(5):
                ok, test = cap.read()
                if ok and test is not None:
                    break
                time.sleep(0.2)
            else:
                raise RuntimeError("No frames received from RTSP stream")

            with self._lock:
                self._capture = cap
                self._active_source = url
                self._fallback_active = False
                self._actual_width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or test.shape[1])
                self._actual_height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or test.shape[0])
                self._error = ""
                self._last_error_logged = ""
            self._motion.reset()
            LOG.info(
                "IP Camera %s opened: %s (%sx%s)",
                self.info.id,
                _redact_url(url),
                self._actual_width,
                self._actual_height,
            )
            return True

        except Exception as exc:
            self._set_error(f"Failed to open IP camera {_redact_url(url)}: {exc}")
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass
            return False

    def _read_frame(self) -> tuple[bool, Optional[np.ndarray]]:
        assert self._capture is not None
        ok, frame = self._capture.read()
        if not ok or frame is None:
            now = time.monotonic()
            if now - self._last_reconnect > self._reconnect_delay:
                self._last_reconnect = now
                LOG.warning("IP Camera %s frame read failed, attempting reconnect", self.info.id)
                self._close_capture()
                self._open_capture()
        return bool(ok), frame

    def _close_capture(self) -> None:
        with self._lock:
            cap = self._capture
            self._capture = None
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass
        self._online = False


class VirtualCameraSource(CameraSource):
    """Virtual camera (test patterns, simulators)."""

    def __init__(
        self,
        info: CameraInfo,
        settings: CameraSettings,
        motion_settings: MotionSettings,
        *,
        camera_index: int = 0,
    ) -> None:
        super().__init__(info, settings, motion_settings, camera_index=camera_index)
        self._simulated = True
        self._sim_background: Optional[np.ndarray] = None
        self._sim_started = 0.0
        self._pattern = info.metadata.get("pattern", "gradient")

    def _is_capture_open(self) -> bool:
        return True

    def _get_backend_name(self) -> str:
        return "virtual"

    def _open_capture(self) -> bool:
        self._simulated = True
        self._actual_width = self._settings.width
        self._actual_height = self._settings.height
        self._error = ""
        self._motion.reset()
        self._sim_started = time.monotonic()
        LOG.info("Virtual camera %s started (%s)", self.info.id, self._pattern)
        return True

    def _read_frame(self) -> tuple[bool, Optional[np.ndarray]]:
        return True, self._sim_frame(self._settings, time.monotonic() - self._sim_started)

    def _close_capture(self) -> None:
        self._online = False

    def _sim_frame(self, settings: CameraSettings, elapsed: float) -> np.ndarray:
        width, height = settings.width, settings.height
        if self._sim_background is None or self._sim_background.shape[:2] != (height, width):
            self._sim_background = self._build_pattern_background(width, height, self._pattern)
        frame = self._sim_background.copy()
        stamp = datetime.now().strftime("%Y-%m-%d  %H:%M:%S")
        scale = max(0.55, width / 2600.0)
        cv2.putText(
            frame,
            stamp,
            (int(width * 0.03), int(height * 0.955)),
            cv2.FONT_HERSHEY_SIMPLEX,
            scale,
            (235, 240, 240),
            max(1, int(width / 900)),
            cv2.LINE_AA,
        )
        cv2.putText(
            frame,
            f"VIRTUAL: {self.info.name} ({self._pattern})",
            (int(width * 0.62), int(height * 0.07)),
            cv2.FONT_HERSHEY_SIMPLEX,
            scale * 0.75,
            (150, 200, 120),
            max(1, int(width / 1100)),
            cv2.LINE_AA,
        )
        return frame

    @staticmethod
    def _build_pattern_background(width: int, height: int, pattern: str) -> np.ndarray:
        if pattern == "color_bars":
            frame = np.zeros((height, width, 3), dtype=np.uint8)
            bar_width = width // 8
            colors = [
                (255, 255, 255), (255, 255, 0), (0, 255, 255), (0, 255, 0),
                (255, 0, 255), (255, 0, 0), (0, 0, 255), (0, 0, 0)
            ]
            for i, color in enumerate(colors):
                x1 = i * bar_width
                x2 = (i + 1) * bar_width
                frame[:, x1:x2] = color
            return frame
        elif pattern == "zone_plate":
            frame = np.zeros((height, width, 3), dtype=np.uint8)
            cx, cy = width // 2, height // 2
            for y in range(height):
                for x in range(width):
                    dx = x - cx
                    dy = y - cy
                    r = np.sqrt(dx*dx + dy*dy)
                    val = int(128 + 127 * np.sin(r * 0.05))
                    frame[y, x] = (val, val, val)
            return frame
        else:
            top = np.array([34, 28, 24], dtype=np.float32)
            bottom = np.array([58, 50, 44], dtype=np.float32)
            gradient = np.linspace(0, 1, height, dtype=np.float32)[:, None, None]
            frame = (top * (1 - gradient) + bottom * gradient).astype(np.uint8)
            frame = np.repeat(frame, width, axis=1)
            floor_y = int(height * 0.74)
            frame[floor_y:] = (42, 40, 38)
            return frame


def create_camera_source(
    info: CameraInfo,
    settings: CameraSettings,
    motion_settings: MotionSettings,
    camera_index: int = 0,
) -> CameraSource:
    """Factory function to create camera source from CameraInfo."""
    if info.type == CameraType.LOCAL:
        return LocalCameraSource(info, settings, motion_settings, camera_index=camera_index)
    elif info.type == CameraType.IP:
        return IPCameraSource(info, settings, motion_settings, camera_index=camera_index)
    elif info.type == CameraType.VIRTUAL:
        return VirtualCameraSource(info, settings, motion_settings, camera_index=camera_index)
    else:
        raise ValueError(f"Unknown camera type: {info.type}")
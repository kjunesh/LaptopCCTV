"""Camera capture, JPEG stream fan-out and motion detection loop."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

import cv2
import numpy as np

from .motion import MotionDetector, MotionResult
from .settings_store import CameraSettings, MotionSettings
from .utils import get_lan_ip, parse_camera_source

LOG = logging.getLogger("laptopcctv.camera")


@dataclass(frozen=True)
class StreamFrame:
    profile: str
    jpeg: bytes
    frame_id: int
    timestamp: float
    width: int
    height: int
    camera_name: str
    camera_id: str = "primary"
    camera_index: int = 0


class CameraManager:
    def __init__(
        self,
        settings: CameraSettings,
        motion_settings: MotionSettings,
        *,
        camera_id: str = "primary",
        camera_index: int = 0,
    ) -> None:
        self._lock = threading.RLock()
        self._frame_condition = threading.Condition(self._lock)
        self._settings = settings
        self._camera_id = camera_id
        self._camera_index = camera_index
        self._active_source = settings.source
        self._fallback_active = False
        self._motion = MotionDetector(motion_settings)
        self._stop = threading.Event()
        self._restart = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._capture: Optional[cv2.VideoCapture] = None
        self._latest_frame: Optional[np.ndarray] = None
        self._latest_ts = 0.0
        self._frame_id = 0
        self._stream_frames: dict[str, StreamFrame] = {}
        self._online = False
        self._simulated = False
        self._actual_width = 0
        self._actual_height = 0
        self._actual_fps = 0.0
        self._last_frame_ts = 0.0
        self._error = "Camera starting"
        self._last_error_logged = ""
        self._motion_result = MotionResult()
        self._recorder: Optional[Any] = None
        self._on_video: Optional[Callable[[StreamFrame], None]] = None
        self._started_at = time.monotonic()
        self._opened_at = 0.0
        self._reconnects = 0
        self._frames_read = 0
        self._last_jpeg_ts: dict[str, float] = {"hi": 0.0, "lo": 0.0}
        self._last_motion_check = 0.0
        self._sim_background: Optional[np.ndarray] = None
        self._sim_started = 0.0

    # ------------------------------------------------------------------- wires
    def attach(self, recorder: Any = None, on_video: Optional[Callable[[StreamFrame], None]] = None) -> None:
        self._recorder = recorder
        self._on_video = on_video

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="camera-capture", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._frame_condition:
            self._frame_condition.notify_all()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=5)
        self._close_capture()
        self._thread = None

    def reconfigure(self, camera: CameraSettings, motion: Optional[MotionSettings] = None) -> None:
        with self._lock:
            self._settings = camera
            if motion is not None:
                self._motion.reconfigure(motion)
        self._restart.set()
        with self._frame_condition:
            self._frame_condition.notify_all()

    def restart(self) -> None:
        """Reopen the capture device without changing settings."""

        self._restart.set()
        with self._frame_condition:
            self._frame_condition.notify_all()

    # ------------------------------------------------------------------ public
    @property
    def settings(self) -> CameraSettings:
        with self._lock:
            return self._settings

    @property
    def camera_id(self) -> str:
        return self._camera_id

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
        with self._lock:
            online = self._online
            age = now - self._last_frame_ts if self._last_frame_ts else None
            recorder_status = self._recorder.status() if self._recorder else None
            audio_status = self._recorder.audio_status() if self._recorder else None
            return {
                "camera_id": self._camera_id,
                "camera_index": self._camera_index,
                "running": self.running,
                "online": online,
                "simulated": self._simulated,
                "name": self._settings.name,
                "source": self._settings.source,
                "source_active": self._active_source,
                "fallback_active": self._fallback_active,
                "auto_fallback": self._settings.auto_fallback,
                "backend": self._settings.backend,
                "width": self._actual_width or self._settings.width,
                "height": self._actual_height or self._settings.height,
                "fps_target": self._settings.fps,
                "fps": round(self._actual_fps, 1),
                "last_frame_age_s": round(age, 2) if age is not None else None,
                "frames_read": self._frames_read,
                "reconnects": self._reconnects,
                "error": self._error,
                "uptime_s": int(now - self._started_at),
                "opened_at": self._opened_at,
                "motion": self._motion.status,
                "recording": recorder_status,
                "audio": audio_status,
            }

    # ------------------------------------------------------------------ capture
    def _run(self) -> None:
        self._sim_started = time.monotonic()
        consecutive_failures = 0
        while not self._stop.is_set():
            if self._restart.is_set():
                self._restart.clear()
                self._close_capture()
                self._online = False
                self._error = "Applying camera settings"
                consecutive_failures = 0

            settings = self.settings
            if self._capture is None and not self._simulated:
                if not self._open_capture(settings):
                    self._online = False
                    self._stop.wait(5.0)
                    continue

            started = time.monotonic()
            ok, frame = self._read_frame(settings)
            if not ok or frame is None:
                consecutive_failures += 1
                self._online = False
                self._error = "Camera stopped returning frames"
                if consecutive_failures >= 15:
                    LOG.warning("Camera read failed %s times; reconnecting", consecutive_failures)
                    self._close_capture()
                    self._reconnects += 1
                    self._stop.wait(2.0)
                else:
                    self._stop.wait(0.15)
                continue
            consecutive_failures = 0
            now = time.monotonic()
            if now - self._last_frame_ts <= 0.0001:
                continue
            if self._last_frame_ts:
                instant = 1.0 / max(1e-6, now - self._last_frame_ts)
                self._actual_fps = instant if self._actual_fps <= 0 else self._actual_fps * 0.9 + instant * 0.1
            self._last_frame_ts = now
            self._frames_read += 1
            try:
                self._process_frame(frame, settings, now, started)
            except Exception:
                LOG.exception("Frame processing failed")
            if not self._online:
                self._online = True
                self._error = ""
                self._opened_at = now
            # Pace simulators / cameras that ignore the requested FPS.
            target = 1.0 / max(1, settings.fps)
            elapsed = time.monotonic() - started
            if elapsed < target:
                self._stop.wait(target - elapsed)
        self._close_capture()

    def _read_frame(self, settings: CameraSettings) -> tuple[bool, Optional[np.ndarray]]:
        if self._simulated:
            return True, self._sim_frame(settings, time.monotonic() - self._sim_started)
        assert self._capture is not None
        ok, frame = self._capture.read()
        return bool(ok), frame

    def _process_frame(
        self,
        frame: np.ndarray,
        settings: CameraSettings,
        now: float,
        capture_started: float,
    ) -> None:
        brightness = int(getattr(settings, "brightness", 100) or 100)
        if brightness != 100:
            frame = cv2.convertScaleAbs(frame, alpha=brightness / 100.0, beta=0)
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

        # Motion detection at up to 10 checks/second. The secondary camera is
        # live-view only, so skip the extra CPU work.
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
                    "hi",
                    hi_jpeg,
                    frame_id,
                    now,
                    width,
                    height,
                    settings.name,
                    self._camera_id,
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
                        "lo",
                        low_jpeg,
                        frame_id,
                        now,
                        low_frame.shape[1],
                        low_frame.shape[0],
                        settings.name,
                        self._camera_id,
                        self._camera_index,
                    )
                )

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
                )
            except Exception:
                LOG.exception("Recorder frame processing failed")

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
                LOG.debug("Live video publisher failed", exc_info=True)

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

    # -------------------------------------------------------------- open/close
    def _open_capture(self, settings: CameraSettings) -> bool:
        try:
            source = parse_camera_source(settings.source)
        except ValueError as exc:
            self._set_error(str(exc))
            return False

        if source == "simulator":
            self._simulated = True
            self._capture = None
            self._active_source = "simulator"
            self._fallback_active = False
            self._actual_width = settings.width
            self._actual_height = settings.height
            self._error = ""
            self._motion.reset()
            LOG.info("Camera simulator started at %sx%s", settings.width, settings.height)
            return True

        self._simulated = False
        self._fallback_active = False
        self._active_source = str(source)
        try:
            cap, backend, test = self._open_device(source, settings)
        except Exception as exc:
            self._set_error(f"Camera {settings.source!r} unavailable: {exc}")
            cap = None
        else:
            self._install_capture(cap, test, settings, backend, str(source), fallback=False)
            return True

        # The configured index can change when a laptop is replaced or a USB
        # camera is moved to a different port.  Try the other detected cameras
        # once before reporting the camera offline.
        if isinstance(source, int) and settings.auto_fallback:
            from .camera_devices import available_camera_indices

            candidates = [
                index
                for index in available_camera_indices(settings.backend)
                if index != source
            ]
            for index in candidates:
                try:
                    cap, backend, test = self._open_device(index, settings, backend_only=True)
                except Exception:
                    continue
                self._install_capture(cap, test, settings, backend, str(index), fallback=True)
                LOG.warning(
                    "Configured camera source %r was unavailable; using camera %s instead",
                    settings.source,
                    index,
                )
                return True

        hint = (
            "Check that the camera is connected, not used by another app, and that "
            "Windows Settings > Privacy > Camera allows desktop apps to use it. "
            "Use Detect cameras in Settings to see the current device numbers."
        )
        self._set_error(f"Could not open camera source {settings.source!r}. {hint}")
        return False

    def _open_device(
        self,
        source: str | int,
        settings: CameraSettings,
        *,
        backend_only: bool = False,
    ) -> tuple[cv2.VideoCapture, Optional[int], np.ndarray]:
        """Open one source and read a test frame.

        ``backend_only`` limits fallback attempts to the preferred backend so a
        missing USB device cannot stall startup on every possible backend.
        """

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
            "Camera opened: %s (%sx%s requested %sx%s, camera %s, backend %s%s)",
            active_source,
            actual_width,
            actual_height,
            settings.width,
            settings.height,
            self._camera_id,
            self._backend_name(backend),
            ", automatic fallback" if fallback else "",
        )


    def _set_error(self, message: str) -> None:
        self._error = message
        if message != self._last_error_logged:
            LOG.error(message)
            self._last_error_logged = message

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

    # --------------------------------------------------------------- simulator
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
            "SIMULATED CAMERA",
            (int(width * 0.62), int(height * 0.07)),
            cv2.FONT_HERSHEY_SIMPLEX,
            scale * 0.75,
            (150, 200, 120),
            max(1, int(width / 1100)),
            cv2.LINE_AA,
        )
        # A person-shaped object crosses the scene every 18 seconds so the
        # installer/demo shows motion events without hardware.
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

    def _build_sim_background(self, width: int, height: int) -> np.ndarray:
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
        # Window with blinds.
        x1, y1 = int(width * 0.06), int(height * 0.14)
        x2, y2 = int(width * 0.37), int(height * 0.5)
        cv2.rectangle(frame, (x1, y1), (x2, y2), (128, 142, 153), -1)
        for offset in range(int(height * 0.06), y2 - y1, int(height * 0.055)):
            cv2.line(frame, (x1, y1 + offset), (x2, y1 + offset), (95, 108, 118), max(1, height // 240))
        cv2.rectangle(frame, (x1, y1), (x2, y2), (36, 38, 40), max(1, height // 180))
        cx = (x1 + x2) // 2
        cy = (y1 + y2) // 2
        cv2.line(frame, (cx, y1), (cx, y2), (36, 38, 40), max(1, height // 240))
        cv2.line(frame, (x1, cy), (x2, cy), (36, 38, 40), max(1, height // 240))
        # Plant.
        pot_x = int(width * 0.82)
        pot_y = int(height * 0.68)
        cv2.rectangle(frame, (pot_x, pot_y), (pot_x + int(width * 0.07), int(height * 0.8)), (52, 62, 72), -1)
        cv2.ellipse(frame, (pot_x + int(width * 0.035), pot_y - int(height * 0.03)), (int(width * 0.06), int(height * 0.08)), 0, 0, 360, (40, 80, 45), -1)
        grain = np.random.default_rng(7).integers(-5, 6, (height, width, 1), dtype=np.int16)
        frame = np.clip(frame.astype(np.int16) + grain, 0, 255).astype(np.uint8)
        return frame

    def lan_url_hint(self, port: int) -> str:
        return f"http://{get_lan_ip()}:{port}"

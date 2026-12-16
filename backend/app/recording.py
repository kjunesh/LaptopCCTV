"""Recording engine: H.264 video, synchronized audio, motion/continuous modes."""

from __future__ import annotations

import json
import logging
import queue
import secrets
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

import cv2
import numpy as np

from .audio import AudioManager, WaveSink
from .config import AppPaths
from .database import Database
from .models import MotionEvent, Recording
from .motion import MotionResult
from .settings_store import MotionSettings, RecordingSettings, RuntimeSettings
from .utils import (
    ffmpeg_command,
    find_ffmpeg,
    iso_utc,
    new_process_kwargs,
    timestamp_slug,
    utcnow,
)

LOG = logging.getLogger("laptopcctv.recording")


class RecordingError(RuntimeError):
    pass


class FFmpegVideoWriter:
    def __init__(self, path: Path, width: int, height: int, fps: int, ffmpeg: str) -> None:
        self.path = path
        self.width = width - (width % 2)
        self.height = height - (height % 2)
        self.fps = fps
        self._stderr: list[str] = []
        self._stderr_thread = threading.Thread(target=self._drain, name="ffmpeg-stderr", daemon=True)
        self._failed = ""
        path.parent.mkdir(parents=True, exist_ok=True)
        args = [
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            f"{self.width}x{self.height}",
            "-r",
            str(fps),
            "-i",
            "-",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(path),
        ]
        self.process = subprocess.Popen(
            ffmpeg_command(ffmpeg, args),
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            **new_process_kwargs(),
        )
        self._stderr_thread.start()
        time.sleep(0.2)
        if self.process.poll() is not None:
            raise RecordingError(self.error_text() or "ffmpeg exited during startup")

    def _drain(self) -> None:
        if self.process.stderr is None:
            return
        try:
            for raw in iter(self.process.stderr.readline, b""):
                line = raw.decode("utf-8", errors="replace").strip()
                if line:
                    self._stderr.append(line)
                    self._stderr = self._stderr[-30:]
        except Exception:
            pass

    def error_text(self) -> str:
        return " | ".join(self._stderr[-4:])

    def write(self, frame: np.ndarray) -> None:
        if self.process.poll() is not None or self.process.stdin is None:
            self._failed = self.error_text() or "ffmpeg stopped"
            return
        if frame.shape[1] != self.width or frame.shape[0] != self.height:
            frame = cv2.resize(frame, (self.width, self.height), interpolation=cv2.INTER_AREA)
        try:
            self.process.stdin.write(frame.tobytes())
        except (BrokenPipeError, OSError) as exc:
            self._failed = f"{exc} {self.error_text()}".strip()

    def close(self) -> None:
        if self.process.stdin is not None:
            try:
                self.process.stdin.close()
            except Exception:
                pass
        try:
            code = self.process.wait(timeout=25)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            try:
                code = self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                code = -9
        if self._stderr_thread.is_alive():
            self._stderr_thread.join(timeout=2)
        if code != 0 or self._failed:
            LOG.warning("ffmpeg writer ended with code %s: %s", code, self._failed or self.error_text())
        if self.path.exists() and self.path.stat().st_size < 1024:
            try:
                self.path.unlink()
            except OSError:
                pass


class OpenCVVideoWriter:
    def __init__(self, path: Path, width: int, height: int, fps: int) -> None:
        self.path = path
        width -= width % 2
        height -= height % 2
        self.width = width
        self.height = height
        fourcc = "mp4v" if path.suffix.lower() == ".mp4" else "MJPG"
        self.writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*fourcc), fps, (width, height))
        if not self.writer.isOpened():
            self.writer.release()
            raise RecordingError(f"OpenCV could not open a {fourcc} writer")

    def write(self, frame: np.ndarray) -> None:
        if frame.shape[1] != self.width or frame.shape[0] != self.height:
            frame = cv2.resize(frame, (self.width, self.height), interpolation=cv2.INTER_AREA)
        self.writer.write(frame)

    def close(self) -> None:
        self.writer.release()


def create_writer(
    temp_dir: Path, stem: str, width: int, height: int, fps: int, ffmpeg: Optional[str]
) -> tuple[Any, Path, str]:
    temp_dir.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    if ffmpeg:
        path = temp_dir / f"{stem}.mp4"
        try:
            writer = FFmpegVideoWriter(path, width, height, fps, ffmpeg)
            return writer, path, "ffmpeg-h264"
        except Exception as exc:
            errors.append(f"ffmpeg: {exc}")
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
    for suffix, encoder in ((".mp4", "opencv-mp4v"), (".avi", "opencv-mjpeg")):
        path = temp_dir / f"{stem}{suffix}"
        try:
            if suffix == ".mp4":
                writer = OpenCVVideoWriter(path, width, height, fps)
            else:
                writer = OpenCVVideoWriter(path, width, height, fps)
            return writer, path, encoder
        except Exception as exc:
            errors.append(f"{encoder}: {exc}")
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
    raise RecordingError("; ".join(errors) or "No video encoder is available")


@dataclass
class Session:
    stem: str
    mode: str
    final_dir: Path
    writer: Any
    temp_video: Path
    recording_id: int
    started_mono: float
    started_at: datetime
    started_wall: float
    width: int
    height: int
    thumbnail_rel: Optional[str]
    fps: int = 0
    event_id: Optional[int] = None
    sink: Optional[WaveSink] = None
    audio_path: Optional[Path] = None
    next_enqueue: float = 0.0
    last_motion: float = 0.0
    frames: int = 0
    dropped: int = 0


@dataclass
class FinalizeJob:
    recording_id: int
    stem: str
    temp_video: Path
    wav_path: Optional[Path]
    final_dir: Path
    duration_s: float
    video_duration_s: float
    audio_duration_s: Optional[float]
    end_at: datetime
    mode: str
    thumbnail_rel: Optional[str]
    event_id: Optional[int]
    width: int
    height: int
    dropped: int


class Recorder:
    def __init__(
        self,
        db: Database,
        paths: AppPaths,
        settings: RuntimeSettings,
        audio: AudioManager,
        on_motion_alert: Optional[Callable[[dict], None]] = None,
    ) -> None:
        self.db = db
        self.paths = paths
        self.audio = audio
        self._settings = settings.recording
        self._motion_cfg: MotionSettings = settings.motion
        self._camera_name = settings.camera.name
        self._on_motion_alert = on_motion_alert
        self._lock = threading.RLock()
        self._ffmpeg = find_ffmpeg()
        self._write_queue: "queue.Queue[Any]" = queue.Queue(maxsize=32)
        self._finalize_queue: "queue.Queue[Optional[FinalizeJob]]" = queue.Queue()
        self._writer_thread: Optional[threading.Thread] = None
        self._finalizer_thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._current: Optional[Session] = None
        self._open_event_id: Optional[int] = None
        self._event_last_motion = 0.0
        self._last_event_created = 0.0
        self._last_event_end = 0.0
        self._pending_restart = False
        self._next_start_attempt = 0.0
        self._status_encoder = ""
        self._last_cleanup = 0.0
        self._recordings_dir = self._resolve_recordings_dir(settings.recording)
        self._temp_dir = paths.temp_dir / "recording"
        self._temp_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_recordings_dir(self, settings: RecordingSettings) -> Path:
        if settings.directory:
            target = (self.paths.data_dir / settings.directory).resolve()
            try:
                target.relative_to(self.paths.data_dir.resolve())
            except ValueError:
                LOG.warning("Recording directory outside data dir rejected: %s", target)
                return self.paths.recordings_dir
            target.mkdir(parents=True, exist_ok=True)
            return target
        return self.paths.recordings_dir

    # ------------------------------------------------------------- lifecycle
    def start(self) -> None:
        if self._writer_thread and self._writer_thread.is_alive():
            return
        self._stop.clear()
        self._writer_thread = threading.Thread(target=self._writer_loop, name="recording-writer", daemon=True)
        self._finalizer_thread = threading.Thread(target=self._finalizer_loop, name="recording-finalizer", daemon=True)
        self._writer_thread.start()
        self._finalizer_thread.start()
        LOG.info("Recorder started (mode=%s, encoder=%s)", self._settings.mode, "ffmpeg" if self._ffmpeg else "opencv")

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            now = time.monotonic()
            if self._current is not None:
                self._end_session(now, "shutdown")
            self._close_open_event(now)
        try:
            self._write_queue.put_nowait(None)
        except queue.Full:
            try:
                self._write_queue.put(None, timeout=3)
            except queue.Full:
                LOG.error("Recording queue is full during shutdown")
        if self._writer_thread and self._writer_thread.is_alive():
            self._writer_thread.join(timeout=20)
        try:
            self._finalize_queue.put_nowait(None)
        except queue.Full:
            pass
        if self._finalizer_thread and self._finalizer_thread.is_alive():
            self._finalizer_thread.join(timeout=60)
        for sink in list(getattr(self.audio, "_sinks", [])):
            try:
                sink.close()
            except Exception:
                pass
        LOG.info("Recorder stopped")

    def configure(self, settings: RuntimeSettings) -> None:
        with self._lock:
            previous = self._settings
            self._settings = settings.recording
            self._motion_cfg = settings.motion
            self._camera_name = settings.camera.name
            self._recordings_dir = self._resolve_recordings_dir(settings.recording)
            if previous.mode != settings.recording.mode:
                self._pending_restart = True
                self._next_start_attempt = 0.0

    def set_mode(self, mode: str) -> None:
        """Change the active recording mode without persisting a settings change."""

        if mode not in {"off", "motion", "continuous"}:
            return
        with self._lock:
            current = self._settings.mode
            if current == mode:
                return
            self._settings = self._settings.model_copy(update={"mode": mode})
            self._pending_restart = True
            self._next_start_attempt = 0.0
        LOG.info("Recording mode changed at runtime: %s -> %s", current, mode)

    # ---------------------------------------------------------------- frames
    def process(
        self,
        *,
        frame: np.ndarray,
        now: float,
        wall_time: float,
        motion: MotionResult,
        hi_jpeg: Optional[bytes],
        camera_name: str,
        resolution: tuple[int, int],
        fps: int,
        camera_id: str = "",
    ) -> None:
        with self._lock:
            self._camera_name = camera_name or self._camera_name
            if self._pending_restart:
                self._pending_restart = False
                if self._current is not None:
                    self._end_session(now, "settings changed")
                if self._settings.mode != "continuous":
                    self._close_open_event(now)
            mode = self._settings.mode
            if mode == "continuous":
                self._process_continuous(frame, now, wall_time, motion, hi_jpeg, resolution, fps)
            elif mode == "motion":
                self._process_motion(frame, now, wall_time, motion, hi_jpeg, resolution, fps)
            else:
                self._process_events_only(frame, now, wall_time, motion, hi_jpeg)

    def _process_continuous(
        self,
        frame: np.ndarray,
        now: float,
        wall_time: float,
        motion: MotionResult,
        hi_jpeg: Optional[bytes],
        resolution: tuple[int, int],
        fps: int,
    ) -> None:
        if self._current is None:
            if now < self._next_start_attempt:
                return
            self._start_session(
                frame, now, wall_time, motion, hi_jpeg, resolution, fps, mode="continuous"
            )
        if self._current is None:
            return
        if now - self._current.started_mono >= max(60, self._settings.segment_minutes * 60):
            self._end_session(now, "segment complete")
            self._start_session(
                frame, now, wall_time, motion, hi_jpeg, resolution, fps, mode="continuous"
            )
        if self._current is None:
            return
        self._enqueue_frame(frame, now)
        self._track_continuous_event(frame, now, wall_time, motion, hi_jpeg, self._current.recording_id)

    def _process_motion(
        self,
        frame: np.ndarray,
        now: float,
        wall_time: float,
        motion: MotionResult,
        hi_jpeg: Optional[bytes],
        resolution: tuple[int, int],
        fps: int,
    ) -> None:
        if self._current is None:
            if not motion.triggered:
                return
            if self._last_event_end and now - self._last_event_end < self._motion_cfg.cooldown_seconds:
                return
            if now < self._next_start_attempt:
                return
            self._start_session(frame, now, wall_time, motion, hi_jpeg, resolution, fps, mode="motion")
            if self._current is not None:
                self._current.last_motion = now
                self._enqueue_frame(frame, now)
            return
        if motion.active or motion.triggered:
            self._current.last_motion = now
        if now - self._current.last_motion >= self._motion_cfg.post_roll_seconds:
            self._end_session(now, "motion ended")
            return
        self._enqueue_frame(frame, now)

    def _process_events_only(
        self,
        frame: np.ndarray,
        now: float,
        wall_time: float,
        motion: MotionResult,
        hi_jpeg: Optional[bytes],
    ) -> None:
        if motion.active and self._open_event_id is not None:
            self._event_last_motion = now
        if (
            motion.triggered
            and self._open_event_id is None
            and (not self._last_event_created or now - self._last_event_created >= self._cooldown())
        ):
            self._create_motion_event(frame, wall_time, motion, hi_jpeg, None)
        if self._open_event_id is not None and not motion.active and now - self._event_last_motion > 2.0:
            self._close_open_event(now)

    def _cooldown(self) -> int:
        return self._motion_cfg.cooldown_seconds

    def _track_continuous_event(
        self,
        frame: np.ndarray,
        now: float,
        wall_time: float,
        motion: MotionResult,
        hi_jpeg: Optional[bytes],
        recording_id: int,
    ) -> None:
        if motion.active and self._open_event_id is not None:
            self._event_last_motion = now
        if (
            motion.triggered
            and self._open_event_id is None
            and (not self._last_event_created or now - self._last_event_created >= self._cooldown())
        ):
            self._create_motion_event(frame, wall_time, motion, hi_jpeg, recording_id)
        if self._open_event_id is not None and not motion.active and now - self._event_last_motion > 2.0:
            self._close_open_event(now)

    # --------------------------------------------------------------- sessions
    def _new_stem(self, local_dt: datetime, mode: str) -> str:
        base = f"{timestamp_slug(local_dt)}_{mode}_{secrets.token_hex(2)}"
        return base

    def _start_session(
        self,
        frame: np.ndarray,
        now: float,
        wall_time: float,
        motion: MotionResult,
        hi_jpeg: Optional[bytes],
        resolution: tuple[int, int],
        fps: int,
        *,
        mode: str,
    ) -> None:
        local_dt = datetime.fromtimestamp(wall_time)
        final_dir = self._recordings_dir / local_dt.strftime("%Y-%m-%d")
        final_dir.mkdir(parents=True, exist_ok=True)
        stem = self._new_stem(local_dt, mode)
        width, height = resolution
        started_at = utcnow()

        recording_id = self._create_recording_row(started_at, mode)
        try:
            writer, temp_video, encoder = create_writer(
                self._temp_dir, stem, width, height, self._settings.fps, self._ffmpeg
            )
        except Exception as exc:
            LOG.error("Could not start recording: %s", exc)
            self._next_start_attempt = now + 10.0
            self._update_recording_failed(recording_id, str(exc))
            if mode == "motion":
                self._create_motion_event(frame, wall_time, motion, hi_jpeg, None)
                self._last_event_end = now
            return

        thumbnail_rel = self._save_snapshot(frame, hi_jpeg, "recordings", stem)
        audio_path = self._temp_dir / f"{stem}.wav"
        sink = self.audio.new_sink(audio_path, now) if self._settings.mode != "off" else None
        session = Session(
            stem=stem,
            mode=mode,
            final_dir=final_dir,
            writer=writer,
            temp_video=temp_video,
            recording_id=recording_id,
            started_mono=now,
            started_at=started_at,
            started_wall=wall_time,
            width=width,
            height=height,
            thumbnail_rel=thumbnail_rel,
            fps=self._settings.fps,
            sink=sink,
            audio_path=audio_path if sink else None,
            last_motion=now,
            next_enqueue=now,
        )
        self._current = session
        self._status_encoder = encoder
        self._next_start_attempt = 0.0
        if mode == "motion":
            event_id = self._create_motion_event(
                frame, wall_time, motion, hi_jpeg, recording_id, thumbnail_rel=thumbnail_rel
            )
            session.event_id = event_id
        LOG.info(
            "Recording started: %s (%sx%s @ %sfps, %s%s)",
            temp_video.name,
            width,
            height,
            self._settings.fps,
            encoder,
            ", audio" if sink else "",
        )

    def _end_session(self, now: float, reason: str) -> None:
        session = self._current
        if session is None:
            return
        self._current = None
        wav_path: Optional[Path] = None
        audio_duration: Optional[float] = None
        if session.sink is not None:
            self.audio.remove_sink(session.sink)
            wav_path = session.sink.close()
            audio_duration = session.sink.duration
        if self._open_event_id is not None:
            self._close_open_event(now)
        if session.event_id is not None:
            with self.db.session() as db:
                event = db.get(MotionEvent, session.event_id)
                if event is not None and event.ended_at is None:
                    event.ended_at = utcnow()
        duration = max(0.0, now - session.started_mono)
        # The video stream is written at a fixed frame rate, so its real
        # duration is determined by the number of frames actually queued.
        video_duration = session.frames / float(max(1, session.fps))
        with self.db.session() as db:
            row = db.get(Recording, session.recording_id)
            if row is not None:
                row.status = "processing"
                row.ended_at = utcnow()
        job = FinalizeJob(
            recording_id=session.recording_id,
            stem=session.stem,
            temp_video=session.temp_video,
            wav_path=wav_path,
            final_dir=session.final_dir,
            duration_s=duration,
            video_duration_s=video_duration,
            audio_duration_s=audio_duration,
            end_at=utcnow(),
            mode=session.mode,
            thumbnail_rel=session.thumbnail_rel,
            event_id=session.event_id,
            width=session.width,
            height=session.height,
            dropped=session.dropped,
        )
        self._queue_close(session.writer, job)
        self._last_event_end = now
        LOG.info(
            "Recording closed: %s (%.1fs wall, %.1fs video, %s, %s frames, %s dropped)",
            session.stem,
            duration,
            video_duration,
            reason,
            session.frames,
            session.dropped,
        )

    def _queue_close(self, writer: Any, job: FinalizeJob) -> None:
        try:
            self._write_queue.put(("close", writer, job), timeout=5)
        except queue.Full:
            LOG.error("Writer queue stuck; closing recording synchronously")
            try:
                writer.close()
            finally:
                self._finalize_queue.put(job)

    def _enqueue_frame(self, frame: np.ndarray, now: float) -> None:
        session = self._current
        if session is None:
            return
        interval = 1.0 / max(1, session.fps)
        # Allow a small amount of jitter so a source running at exactly the
        # target FPS is not skipped because of floating-point rounding.
        if now + interval * 0.05 < session.next_enqueue:
            return
        session.next_enqueue += interval
        if session.next_enqueue <= now:
            # The capture pipeline stalled or the source runs slower than the
            # recording frame rate. Skip the missed slots instead of pushing a
            # burst into the writer, which would make the clip run too fast.
            missed = int((now - session.next_enqueue) // interval) + 1
            session.next_enqueue += missed * interval
        try:
            self._write_queue.put_nowait(("frame", session.writer, frame.copy()))
        except queue.Full:
            session.dropped += 1
            if session.dropped in {10, 100} or session.dropped % 500 == 0:
                LOG.warning("Recording queue full; dropped %s frames", session.dropped)
            return
        session.frames += 1

    # ----------------------------------------------------------------- events
    def _create_motion_event(
        self,
        frame: np.ndarray,
        wall_time: float,
        motion: MotionResult,
        hi_jpeg: Optional[bytes],
        recording_id: Optional[int],
        *,
        thumbnail_rel: Optional[str] = None,
    ) -> Optional[int]:
        occurred_at = utcnow()
        if thumbnail_rel is None:
            stem = timestamp_slug(datetime.fromtimestamp(wall_time)) + "_motion_" + secrets.token_hex(2)
            thumbnail_rel = self._save_snapshot(frame, hi_jpeg, "events", stem)
        try:
            with self.db.session() as db:
                event = MotionEvent(
                    occurred_at=occurred_at,
                    area_percent=round(float(motion.area_percent), 3),
                    snapshot_path=thumbnail_rel,
                    recording_id=recording_id,
                    camera_name=self._camera_name,
                    alert_sent=False,
                    details=json.dumps(
                        {"threshold_percent": motion.threshold_percent, "source": "opencv"}
                    ),
                )
                db.add(event)
                db.flush()
                event_id = event.id
                snapshot_path = event.snapshot_path
        except Exception:
            LOG.exception("Failed to create motion event")
            return None
        self._open_event_id = event_id
        self._event_last_motion = time.monotonic()
        self._last_event_created = time.monotonic()
        if self._on_motion_alert is not None:
            try:
                self._on_motion_alert(
                    {
                        "event_id": event_id,
                        "snapshot_path": snapshot_path,
                        "camera_name": self._camera_name,
                        "occurred_at": iso_utc(occurred_at),
                        "area_percent": round(float(motion.area_percent), 3),
                    }
                )
            except Exception:
                LOG.exception("Motion alert callback failed")
        return event_id

    def _close_open_event(self, now: float) -> None:
        event_id = self._open_event_id
        if event_id is None:
            return
        self._open_event_id = None
        try:
            with self.db.session() as db:
                event = db.get(MotionEvent, event_id)
                if event is not None and event.ended_at is None:
                    event.ended_at = utcnow()
        except Exception:
            LOG.exception("Failed to close motion event %s", event_id)

    # ---------------------------------------------------------------- database
    def _create_recording_row(self, started_at: datetime, mode: str) -> int:
        with self.db.session() as db:
            row = Recording(
                started_at=started_at,
                ended_at=None,
                path="",
                thumbnail_path=None,
                duration_s=0.0,
                size_bytes=0,
                mode=mode,
                has_audio=False,
                status="recording",
                camera_name=self._camera_name,
            )
            db.add(row)
            db.flush()
            return row.id

    def _update_recording_failed(self, recording_id: int, error: str) -> None:
        try:
            with self.db.session() as db:
                row = db.get(Recording, recording_id)
                if row is not None:
                    row.status = "failed"
                    row.error = error[:2000]
                    row.ended_at = utcnow()
        except Exception:
            LOG.exception("Could not mark recording %s failed", recording_id)

    def _save_snapshot(
        self, frame: np.ndarray, hi_jpeg: Optional[bytes], folder: str, stem: str
    ) -> Optional[str]:
        try:
            image = None
            if hi_jpeg:
                image = cv2.imdecode(np.frombuffer(hi_jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
            if image is None:
                image = frame
            if image.shape[1] > 960:
                scale = 960.0 / image.shape[1]
                image = cv2.resize(
                    image,
                    (960, max(2, int(image.shape[0] * scale))),
                    interpolation=cv2.INTER_AREA,
                )
            ok, buffer = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
            if not ok:
                return None
            local_dt = datetime.now()
            target_dir = self.paths.snapshots_dir / folder / local_dt.strftime("%Y-%m-%d")
            target_dir.mkdir(parents=True, exist_ok=True)
            path = target_dir / f"{stem}.jpg"
            path.write_bytes(bytes(buffer))
            return self._relative(path)
        except Exception:
            LOG.exception("Could not save snapshot")
            return None

    def _relative(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.paths.data_dir.resolve()).as_posix()
        except ValueError:
            return path.name

    # ---------------------------------------------------------------- status
    def status(self) -> dict:
        with self._lock:
            session = self._current
            settings = self._settings
            if session is None:
                return {
                    "mode": settings.mode,
                    "active": False,
                    "processing": False,
                    "encoder": self._status_encoder,
                    "queue": self._write_queue.qsize(),
                    "dropped": 0,
                }
            return {
                "mode": settings.mode,
                "active": True,
                "processing": True,
                "recording_id": session.recording_id,
                "file": session.stem,
                "started_at": iso_utc(session.started_at),
                "duration_s": round(time.monotonic() - session.started_mono, 1),
                "encoder": self._status_encoder,
                "has_audio": session.sink is not None,
                "frames": session.frames,
                "dropped": session.dropped,
                "queue": self._write_queue.qsize(),
            }

    def audio_status(self) -> dict:
        return self.audio.status()

    # --------------------------------------------------------------- workers
    def _writer_loop(self) -> None:
        while True:
            item = self._write_queue.get()
            if item is None:
                self._write_queue.task_done()
                return
            try:
                kind = item[0]
                if kind == "frame":
                    _, writer, frame = item
                    writer.write(frame)
                elif kind == "close":
                    _, writer, job = item
                    try:
                        writer.close()
                    except Exception:
                        LOG.exception("Video writer close failed")
                    self._finalize_queue.put(job)
            except Exception:
                LOG.exception("Recording writer command failed")
            finally:
                self._write_queue.task_done()

    def _finalizer_loop(self) -> None:
        while True:
            job = self._finalize_queue.get()
            if job is None:
                self._finalize_queue.task_done()
                return
            try:
                self._finalize(job)
            except Exception:
                LOG.exception("Recording finalization failed")
                try:
                    self._update_recording_failed(job.recording_id, "Finalization failed")
                except Exception:
                    pass
            finally:
                self._finalize_queue.task_done()

    def _finalize(self, job: FinalizeJob) -> None:
        job.final_dir.mkdir(parents=True, exist_ok=True)
        temp = job.temp_video
        has_audio = False
        final_video: Optional[Path] = None
        if not temp.exists():
            self._update_recording_failed(job.recording_id, "Temporary video file is missing")
            return
        if job.wav_path and job.wav_path.exists() and self._ffmpeg and job.wav_path.stat().st_size > 128:
            target = job.final_dir / f"{job.stem}.mp4"
            args = [
                "-i",
                str(temp),
                "-i",
                str(job.wav_path),
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                "64k",
                "-ar",
                "16000",
                "-ac",
                "1",
                "-shortest",
                "-movflags",
                "+faststart",
                str(target),
            ]
            try:
                result = subprocess.run(
                    ffmpeg_command(self._ffmpeg, args),
                    capture_output=True,
                    text=True,
                    timeout=300,
                    **new_process_kwargs(),
                )
                if result.returncode == 0 and target.exists() and target.stat().st_size > 1024:
                    final_video = target
                    has_audio = True
                    LOG.info("Muxed audio into %s", target.name)
                else:
                    LOG.warning("Audio mux failed: %s", (result.stderr or "").strip()[-500:])
                    try:
                        target.unlink(missing_ok=True)
                    except OSError:
                        pass
            except Exception:
                LOG.exception("Audio mux raised")
            finally:
                try:
                    job.wav_path.unlink(missing_ok=True)
                except OSError:
                    pass
        if final_video is None:
            target = job.final_dir / f"{job.stem}{temp.suffix.lower()}"
            try:
                shutil.move(str(temp), str(target))
                final_video = target
            except Exception:
                LOG.exception("Could not move recording into place")
                self._update_recording_failed(job.recording_id, "Could not move recording into place")
                return
        try:
            size = final_video.stat().st_size
        except OSError:
            size = 0
        rel = self._relative(final_video)
        duration = job.video_duration_s
        if has_audio and job.audio_duration_s:
            # ffmpeg muxes with -shortest, so the clip ends at the shorter
            # of the video and audio tracks.
            duration = min(duration, job.audio_duration_s)
        if duration <= 0:
            duration = job.duration_s
        try:
            with self.db.session() as db:
                row = db.get(Recording, job.recording_id)
                if row is not None:
                    row.path = rel
                    row.thumbnail_path = job.thumbnail_rel
                    row.duration_s = round(duration, 2)
                    row.size_bytes = size
                    row.has_audio = has_audio
                    row.ended_at = job.end_at
                    row.status = "ready" if size > 1024 else "failed"
                    if row.status == "failed":
                        row.error = "Recording file is empty"
                if job.event_id is not None:
                    event = db.get(MotionEvent, job.event_id)
                    if event is not None:
                        event.recording_id = job.recording_id
                        if event.ended_at is None:
                            event.ended_at = job.end_at
        except Exception:
            LOG.exception("Could not update recording metadata")
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        LOG.info(
            "Recording ready: %s (%.1f MB, %.1fs%s)%s",
            rel,
            size / 1024 / 1024,
            duration,
            ", audio" if has_audio else "",
            f", {job.dropped} frames dropped" if job.dropped else "",
        )


class RecorderPool:
    """One independent recording pipeline per camera.

    The single ``Recorder`` owns one active session, so feeding frames from
    several cameras into it would mix them into one file.  This pool hides
    that detail from the rest of the app: callers get the same
    ``configure``/``start``/``stop``/``status`` API, while each camera gets its
    own recorder and therefore its own recordings and motion events.
    """

    def __init__(
        self,
        db: Database,
        paths: AppPaths,
        settings: RuntimeSettings,
        audio: AudioManager,
        on_motion_alert: Optional[Callable[[dict], None]] = None,
    ) -> None:
        self._db = db
        self._paths = paths
        self._settings = settings
        self._audio = audio
        self._on_motion_alert = on_motion_alert
        self._lock = threading.RLock()
        self._recorders: dict[str, Recorder] = {}
        self._started = False
        self._mode_override: Optional[str] = None

    def for_camera(self, camera_id: str) -> Recorder:
        """Return (and lazily create) the recorder for one camera."""

        with self._lock:
            recorder = self._recorders.get(camera_id)
            if recorder is None:
                recorder = Recorder(
                    self._db,
                    self._paths,
                    self._settings,
                    self._audio,
                    on_motion_alert=self._on_motion_alert,
                )
                self._recorders[camera_id] = recorder
                if self._mode_override:
                    recorder.set_mode(self._mode_override)
                if self._started:
                    recorder.start()
                LOG.info("Recorder attached to camera %s", camera_id)
            return recorder

    def configure(self, settings: RuntimeSettings) -> None:
        with self._lock:
            self._settings = settings
            for recorder in self._recorders.values():
                recorder.configure(settings)
            if self._mode_override:
                for recorder in self._recorders.values():
                    recorder.set_mode(self._mode_override)

    def current_mode(self) -> str:
        """Mode in effect right now (runtime override wins over stored config)."""
        with self._lock:
            return self._mode_override or self._settings.recording.mode

    def clear_mode(self) -> None:
        """Drop the runtime override and fall back to the persisted mode."""
        with self._lock:
            self._mode_override = None
            persisted = self._settings.recording.mode
            for recorder in self._recorders.values():
                recorder.set_mode(persisted)
        LOG.info("Runtime recording override cleared; mode=%s", persisted)

    def set_mode(self, mode: str) -> None:
        """Apply a runtime-only recording mode to every camera."""

        if mode not in {"off", "motion", "continuous"}:
            return
        with self._lock:
            self._mode_override = mode
            for recorder in self._recorders.values():
                recorder.set_mode(mode)
        LOG.info("Recording pool mode set to %s", mode)

    def start(self) -> None:
        with self._lock:
            self._started = True
            for recorder in self._recorders.values():
                recorder.start()

    def stop(self) -> None:
        with self._lock:
            self._started = False
            for recorder in self._recorders.values():
                recorder.stop()

    def status(self) -> dict[str, Any]:
        with self._lock:
            recorders = dict(self._recorders)
        statuses = {cam_id: recorder.status() for cam_id, recorder in recorders.items()}
        primary = statuses.get("primary")
        if primary is None and statuses:
            primary = next(iter(statuses.values()))
        result: dict[str, Any] = dict(primary or {
            "mode": self._settings.recording.mode,
            "active": False,
            "processing": False,
            "encoder": "",
            "queue": 0,
            "dropped": 0,
        })
        result["cameras"] = statuses
        result["active_cameras"] = [
            cam_id for cam_id, status in statuses.items() if status.get("active")
        ]
        return result

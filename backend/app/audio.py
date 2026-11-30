"""Microphone capture, live PCM packets and WAV sinks for recordings.

Audio is captured at the device's native rate, resampled to 16 kHz mono PCM16
once, then fanned out to (a) WebSocket live viewers and (b) WAV sinks owned by
the recorder.  Timestamps come from the same monotonic clock as video frames so
the two streams can be aligned by the browser and by ffmpeg at finalization.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from .settings_store import AudioSettings

LOG = logging.getLogger("laptopcctv.audio")

LIVE_SAMPLE_RATE = 16000
LIVE_CHANNELS = 1


@dataclass(frozen=True)
class AudioPacket:
    pcm16: bytes
    timestamp: float  # time.monotonic() when the source block began
    sample_rate: int = LIVE_SAMPLE_RATE
    channels: int = LIVE_CHANNELS

    @property
    def duration(self) -> float:
        return len(self.pcm16) / 2.0 / self.sample_rate / self.channels


class WaveSink:
    """Write a private WAV file for one recording segment."""

    def __init__(self, path: Path, start_timestamp: float, sample_rate: int = LIVE_SAMPLE_RATE) -> None:
        self.path = path
        self.start_timestamp = start_timestamp
        self.sample_rate = sample_rate
        self._lock = threading.Lock()
        self._wave: Optional[wave.Wave_write] = None
        self._frames = 0
        self._closed = False
        self._padding_written = False
        self._wave = wave.open(str(path), "wb")
        self._wave.setnchannels(LIVE_CHANNELS)
        self._wave.setsampwidth(2)
        self._wave.setframerate(sample_rate)

    def write(self, packet: AudioPacket) -> None:
        if packet.sample_rate != self.sample_rate:
            return
        pcm = packet.pcm16
        delta = packet.timestamp - self.start_timestamp
        if delta < 0:
            skip = int(-delta * self.sample_rate)
            if skip * 2 >= len(pcm):
                return
            pcm = pcm[skip * 2 :]
            delta = 0.0
        with self._lock:
            if self._closed or self._wave is None:
                return
            if not self._padding_written and delta > 0.02:
                silence_frames = min(int(delta * self.sample_rate), self.sample_rate)
                self._wave.writeframes(b"\x00\x00" * silence_frames)
                self._frames += silence_frames
            self._padding_written = True
            self._wave.writeframes(pcm)
            self._frames += len(pcm) // 2

    def close(self) -> Optional[Path]:
        with self._lock:
            if self._closed:
                return self.path if self._frames > 0 else None
            self._closed = True
            if self._wave is not None:
                try:
                    self._wave.close()
                finally:
                    self._wave = None
        if self._frames <= 0:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass
            return None
        return self.path

    @property
    def duration(self) -> float:
        return self._frames / float(self.sample_rate)


class TalkbackPlayer:
    """Play PCM16 audio received from a browser on the server's default output."""

    def __init__(self, sample_rate: int = 48000) -> None:
        self._sample_rate = sample_rate
        self._lock = threading.Lock()
        self._buffer = bytearray()
        self._stream: Any = None
        self._error = ""

    def start(self) -> bool:
        try:
            import numpy as np
            import sounddevice as sd
        except Exception as exc:  # pragma: no cover - depends on host
            self._error = f"sounddevice is not available: {exc}"
            return False

        def callback(outdata, frames, time_info, status) -> None:  # type: ignore[no-untyped-def]
            needed = frames * 2
            with self._lock:
                if len(self._buffer) >= needed:
                    chunk = bytes(self._buffer[:needed])
                    del self._buffer[:needed]
                else:
                    chunk = bytes(self._buffer) + (b"\x00" * (needed - len(self._buffer)))
                    self._buffer.clear()
            import numpy as np

            outdata[:] = np.frombuffer(chunk, dtype=np.int16).reshape(-1, 1)

        try:
            self._stream = sd.OutputStream(
                samplerate=self._sample_rate,
                channels=1,
                dtype="int16",
                callback=callback,
                blocksize=1024,
            )
            self._stream.start()
            return True
        except Exception as exc:  # pragma: no cover - depends on host
            self._error = str(exc)
            self._stream = None
            return False

    def feed(self, pcm: bytes) -> None:
        if not pcm:
            return
        with self._lock:
            self._buffer.extend(pcm)
            max_bytes = self._sample_rate * 2 * 2  # about 2 seconds
            if len(self._buffer) > max_bytes:
                del self._buffer[: len(self._buffer) - max_bytes]

    def stop(self) -> None:
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
        with self._lock:
            self._buffer.clear()

    @property
    def error(self) -> str:
        return self._error


class AudioManager:
    def __init__(self, settings: AudioSettings) -> None:
        self._settings = settings
        self._lock = threading.RLock()
        self._sinks: list[WaveSink] = []
        self._publisher: Optional[Callable[[AudioPacket], None]] = None
        self._stream = None
        self._worker: Optional[threading.Thread] = None
        self._queue: "queue.Queue[tuple[bytes, float, int]]" = queue.Queue(maxsize=200)
        self._stop = threading.Event()
        self._capturing = False
        self._error = ""
        self._device_name = ""
        self._capture_rate = 0
        self._last_packet_at = 0.0
        self._packets_sent = 0

    # ------------------------------------------------------------- lifecycle
    def configure(self, settings: AudioSettings) -> None:
        previous = self._settings
        with self._lock:
            self._settings = settings
        if not settings.enabled:
            if self._capturing:
                LOG.info("Microphone disabled")
            self.stop()
            return
        device_changed = settings.device != previous.device
        if self._capturing and not device_changed:
            return
        if self._capturing:
            self.stop()
        self.start()

    def set_publisher(self, publisher: Optional[Callable[[AudioPacket], None]]) -> None:
        with self._lock:
            self._publisher = publisher

    def start(self) -> bool:
        with self._lock:
            if self._capturing:
                return True
            settings = self._settings
        if not settings.enabled:
            return False
        try:
            import sounddevice as sd
        except Exception as exc:  # pragma: no cover - depends on host
            self._error = f"sounddevice is not available: {exc}"
            LOG.warning(self._error)
            return False

        device = self._resolve_device(sd, settings.device)
        if device is False:
            return False

        self._stop.clear()
        self._worker = threading.Thread(target=self._worker_loop, name="audio-worker", daemon=True)
        self._worker.start()

        errors: list[str] = []
        for rate in (48000, 44100, 32000, 16000):
            try:
                stream = sd.RawInputStream(
                    samplerate=rate,
                    blocksize=max(256, int(rate / 50)),
                    device=device,
                    channels=1,
                    dtype="int16",
                    callback=self._callback,
                )
                stream.start()
                with self._lock:
                    self._stream = stream
                    self._capture_rate = rate
                    self._capturing = True
                    self._error = ""
                info = sd.query_devices(device, "input") if device is not None else sd.query_devices(kind="input")
                self._device_name = str(info.get("name", "default microphone"))
                LOG.info("Microphone capturing: %s @ %s Hz", self._device_name, rate)
                return True
            except Exception as exc:
                errors.append(f"{rate} Hz: {exc}")
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
        self._error = "; ".join(errors[-2:]) or "Could not open microphone"
        LOG.warning("Microphone unavailable: %s", self._error)
        self._stop.set()
        if self._worker:
            self._worker.join(timeout=2)
        self._worker = None
        return False

    def _resolve_device(self, sd, device_value: str):  # type: ignore[no-untyped-def]
        value = (device_value or "").strip()
        try:
            if not value:
                sd.query_devices(kind="input")
                return None
            if value.isdigit():
                index = int(value)
                sd.query_devices(index, "input")
                return index
            for index, info in enumerate(sd.query_devices()):
                if int(info.get("max_input_channels", 0)) <= 0:
                    continue
                if value.lower() in str(info.get("name", "")).lower():
                    return index
            raise ValueError(f"No input device matching {value!r}")
        except Exception as exc:
            self._error = f"Microphone device error: {exc}"
            LOG.warning(self._error)
            return False

    def stop(self) -> None:
        with self._lock:
            stream = self._stream
            self._stream = None
            self._capturing = False
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                LOG.debug("Error closing microphone stream", exc_info=True)
        self._stop.set()
        worker = self._worker
        if worker and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=2)
        self._worker = None
        self._device_name = ""

    # -------------------------------------------------------------- capture IO
    def _callback(self, indata, frames, time_info, status) -> None:  # type: ignore[no-untyped-def]
        if status:
            LOG.debug("Microphone status: %s", status)
        data = bytes(indata)
        timestamp = time.monotonic()
        try:
            self._queue.put_nowait((data, timestamp, frames))
        except queue.Full:
            try:
                self._queue.get_nowait()
                self._queue.put_nowait((data, timestamp, frames))
            except queue.Empty:
                pass

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            try:
                data, timestamp, frames = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            with self._lock:
                rate = self._capture_rate or 48000
                gain_db = self._settings.gain_db
                live_enabled = self._settings.live_enabled
            pcm = self._convert(data, rate, gain_db)
            if not pcm:
                continue
            packet = AudioPacket(pcm16=pcm, timestamp=timestamp)
            self._last_packet_at = time.monotonic()
            self._packets_sent += 1

            with self._lock:
                sinks = list(self._sinks)
                publisher = self._publisher if live_enabled else None
            for sink in sinks:
                try:
                    sink.write(packet)
                except Exception:
                    LOG.exception("Audio sink write failed")
            if publisher is not None:
                try:
                    publisher(packet)
                except Exception:
                    LOG.debug("Audio publisher failed", exc_info=True)

    def _convert(self, data: bytes, rate: int, gain_db: float) -> bytes:
        if not data:
            return b""
        samples = np.frombuffer(data, dtype=np.int16)
        if samples.size == 0:
            return b""
        if rate != LIVE_SAMPLE_RATE:
            duration = samples.size / float(rate)
            target = max(1, int(duration * LIVE_SAMPLE_RATE))
            old_axis = np.linspace(0.0, 1.0, samples.size, endpoint=False)
            new_axis = np.linspace(0.0, 1.0, target, endpoint=False)
            resampled = np.interp(new_axis, old_axis, samples.astype(np.float32))
        else:
            resampled = samples.astype(np.float32)
        if abs(gain_db) > 0.01:
            resampled = resampled * (10.0 ** (gain_db / 20.0))
        return np.clip(resampled, -32768, 32767).astype(np.int16).tobytes()

    # ------------------------------------------------------------------ sinks
    def add_sink(self, sink: WaveSink) -> None:
        with self._lock:
            self._sinks.append(sink)

    def remove_sink(self, sink: WaveSink) -> None:
        with self._lock:
            try:
                self._sinks.remove(sink)
            except ValueError:
                pass

    def new_sink(self, path: Path, start_timestamp: float) -> Optional[WaveSink]:
        with self._lock:
            if not self._capturing or not self._settings.enabled:
                return None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            sink = WaveSink(path, start_timestamp)
            self.add_sink(sink)
            return sink
        except Exception:
            LOG.exception("Could not create recording audio sink")
            return None

    def live_enabled(self) -> bool:
        with self._lock:
            return bool(self._settings.enabled and self._settings.live_enabled and self._capturing)

    def status(self) -> dict:
        with self._lock:
            capturing = self._capturing
            error = self._error
            device = self._device_name
            enabled = self._settings.enabled
            live_enabled = self._settings.live_enabled
            rate = self._capture_rate
            sinks = len(self._sinks)
        return {
            "enabled": enabled,
            "capturing": capturing,
            "live_enabled": live_enabled,
            "device": device,
            "sample_rate": rate,
            "error": error if enabled and not capturing else "",
            "recording_sinks": sinks,
            "last_packet_age_s": round(time.monotonic() - self._last_packet_at, 2)
            if self._last_packet_at
            else None,
            "packets_sent": self._packets_sent,
        }

    @staticmethod
    def list_devices() -> list[dict]:
        try:
            import sounddevice as sd

            devices = []
            for index, info in enumerate(sd.query_devices()):
                if int(info.get("max_input_channels", 0)) > 0:
                    devices.append(
                        {
                            "index": index,
                            "name": str(info.get("name", f"Device {index}")),
                            "channels": int(info.get("max_input_channels", 0)),
                            "sample_rate": int(info.get("default_samplerate", 0)),
                            "host_api": int(info.get("hostapi", 0)),
                        }
                    )
            return devices
        except Exception as exc:
            LOG.warning("Could not enumerate audio devices: %s", exc)
            return []

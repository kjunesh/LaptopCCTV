"""Multi-camera manager for Lycandrone v3.

Manages multiple camera sources, ONVIF discovery, camera groups, profiles,
and the first-run setup wizard.
"""

from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlparse

import cv2

from .camera_sources import (
    CameraBackend,
    CameraInfo,
    CameraSource,
    CameraType,
    LocalCameraSource,
    IPCameraSource,
    VirtualCameraSource,
    StreamFrame,
    create_camera_source,
)
from .camera_devices import enumerate_camera_devices, available_camera_indices
from .motion import MotionDetector, MotionSettings
from .settings_store import (
    CameraSettings,
    CloudBackupSettings,
    RuntimeSettings,
    SettingsStore,
    WebhookSettings,
    default_settings,
)
from .utils import get_lan_ip, parse_camera_source, utcnow

LOG = logging.getLogger("laptopcctv.multicam")


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _camera_name(value: Any, fallback: str) -> str:
    """Coerce a discovered/config name into a name CameraSettings accepts."""

    text = re.sub(r"[^A-Za-z0-9 _.\-()]", "", str(value or "")).strip()
    return (text or fallback)[:60]


def _checked(data: dict[str, Any], key: str) -> bool:
    """Return whether a form checkbox was checked.

    ``FormData`` omits unchecked boxes entirely, so a missing key means false.
    JSON callers may send real booleans or strings such as ``"on"``.
    """

    if key not in data:
        return False
    value = data.get(key)
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in {"", "0", "false", "off", "no", "none"}


@dataclass
class CameraGroup:
    id: str
    name: str
    description: str = ""
    camera_ids: list[str] = field(default_factory=list)


@dataclass
class CameraProfile:
    id: str
    name: str
    width: int = 1920
    height: int = 1080
    fps: int = 15
    stream_fps: int = 10
    jpeg_quality: int = 70
    low_stream_width: int = 640
    low_stream_fps: int = 5
    low_stream_quality: int = 55
    brightness: int = 100
    night_vision_enabled: bool = False
    night_vision_mode: str = "auto"
    night_vision_strength: int = 70
    night_vision_threshold: int = 50


@dataclass
class OnvifDevice:
    address: str
    port: int
    username: str
    password: str
    name: str
    manufacturer: str
    model: str
    firmware: str
    serial: str
    profiles: list[dict] = field(default_factory=list)
    ptz_support: bool = False
    xaddr: str = ""


class MultiCameraManager:
    """Manages multiple cameras with groups, profiles, and ONVIF discovery."""

    def __init__(
        self,
        settings_store: SettingsStore,
        paths: Any = None,
        alerts: Any = None,
        hub: Any = None,
    ) -> None:
        self._settings_store = settings_store
        self._paths = paths
        self._alerts = alerts
        self._hub = hub
        self._lock = threading.RLock()
        self._cameras: dict[str, CameraSource] = {}
        self._camera_infos: dict[str, CameraInfo] = {}
        self._groups: dict[str, CameraGroup] = {}
        self._profiles: dict[str, CameraProfile] = {}
        self._recorder: Optional[Any] = None
        self._on_video: Optional[Callable[[StreamFrame], None]] = (
            hub.publish_video if hub is not None else None
        )
        self._started = False
        self._discovery_thread: Optional[threading.Thread] = None
        self._discovery_stop = threading.Event()
        self._health_check_thread: Optional[threading.Thread] = None
        self._health_stop = threading.Event()
        self._restart_state: dict[str, tuple[float, float]] = {}

        self._init_default_profiles()
        self._load_from_settings()

    def _init_default_profiles(self) -> None:
        self._profiles = {
            "day": CameraProfile(
                id="day", name="Daytime",
                width=1920, height=1080, fps=15, stream_fps=10,
                jpeg_quality=70, low_stream_width=640, low_stream_fps=5, low_stream_quality=55,
            ),
            "night": CameraProfile(
                id="night", name="Night Vision",
                width=1280, height=720, fps=10, stream_fps=8,
                jpeg_quality=60, low_stream_width=640, low_stream_fps=4, low_stream_quality=50,
                night_vision_enabled=True, night_vision_strength=80, night_vision_threshold=60,
            ),
            "low_bandwidth": CameraProfile(
                id="low_bandwidth", name="Low Bandwidth",
                width=640, height=480, fps=5, stream_fps=3,
                jpeg_quality=40, low_stream_width=320, low_stream_fps=2, low_stream_quality=30,
            ),
            "high_quality": CameraProfile(
                id="high_quality", name="High Quality",
                width=2560, height=1440, fps=30, stream_fps=15,
                jpeg_quality=85, low_stream_width=1280, low_stream_fps=8, low_stream_quality=70,
            ),
        }

    def _load_from_settings(self) -> None:
        runtime = self._settings_store.get()
        for cam_id, cam_data in runtime.cameras.items():
            self._create_source(cam_id, cam_data, runtime.motion)

        for profile_id, profile in runtime.profiles.items():
            self._profiles[profile_id] = CameraProfile(
                id=profile_id,
                name=profile.name,
                width=profile.width,
                height=profile.height,
                fps=profile.fps,
                stream_fps=profile.stream_fps,
                jpeg_quality=profile.jpeg_quality,
                low_stream_width=profile.low_stream_width,
                low_stream_fps=profile.low_stream_fps,
                low_stream_quality=profile.low_stream_quality,
                brightness=profile.brightness,
                night_vision_enabled=profile.night_vision_enabled,
                night_vision_mode=profile.night_vision_mode,
                night_vision_strength=profile.night_vision_strength,
                night_vision_threshold=profile.night_vision_threshold,
            )

        if runtime.groups:
            for grp_id, grp_data in runtime.groups.items():
                self._groups[grp_id] = CameraGroup(
                    id=grp_id, name=grp_data.name, description=grp_data.description,
                    camera_ids=grp_data.camera_ids
                )
        self._reindex_cameras()

    def _create_source(
        self,
        cam_id: str,
        cam_data: Any,
        motion_settings: Any,
    ) -> CameraSource:
        """Build and register a camera source for a settings entry."""

        info = CameraInfo(
            id=cam_id,
            name=cam_data.name,
            type=CameraType(cam_data.type) if hasattr(cam_data, "type") else CameraType.LOCAL,
            source=cam_data.source,
            backend=(
                CameraBackend(cam_data.backend)
                if hasattr(cam_data, "backend")
                else CameraBackend.AUTO
            ),
            enabled=cam_data.enabled,
            width=cam_data.width,
            height=cam_data.height,
            fps=cam_data.fps,
            metadata=cam_data.metadata if hasattr(cam_data, "metadata") else {},
        )
        source = create_camera_source(
            info,
            cam_data,
            motion_settings,
            camera_index=len(self._camera_infos),
        )
        source.attach(self._recorder_for(cam_id), self._on_video)
        self._camera_infos[cam_id] = info
        self._cameras[cam_id] = source
        return source

    def _recorder_for(self, cam_id: str) -> Optional[Any]:
        """Attach the right recording pipeline to a camera.

        A ``RecorderPool`` gives each camera its own recorder; a plain
        ``Recorder`` (used by older callers/tests) stays attached to primary.
        """

        if self._recorder is None:
            return None
        if hasattr(self._recorder, "for_camera"):
            return self._recorder.for_camera(cam_id)
        if cam_id == "primary":
            return self._recorder
        if "primary" in self._camera_infos:
            return None
        first = next(iter(self._camera_infos), None)
        return self._recorder if cam_id == first else None

    def attach(self, recorder: Any = None, on_video: Optional[Callable[[StreamFrame], None]] = None) -> None:
        self._recorder = recorder
        self._on_video = on_video
        for cam_id, cam in self._cameras.items():
            cam.attach(self._recorder_for(cam_id), on_video)

    def set_hub(self, hub: Any) -> None:
        """Set the LiveHub for video publishing."""
        self._on_video = hub.publish_video if hub else None
        for cam_id, cam in self._cameras.items():
            cam.attach(self._recorder_for(cam_id), self._on_video)

    def _reindex_cameras(self) -> None:
        """Keep wire-protocol camera indexes contiguous after add/remove."""

        for index, cam in enumerate(self._cameras.values()):
            cam.set_camera_index(index)
        self._update_excluded_sources()

    def _update_excluded_sources(self) -> None:
        """Stop auto-fallback from silently opening another camera's device."""

        for cam_id, cam in self._cameras.items():
            excluded: set[int] = set()
            for other_id, info in self._camera_infos.items():
                if other_id == cam_id or not info.enabled:
                    continue
                try:
                    excluded.add(int(info.source))
                except (TypeError, ValueError):
                    continue
            cam.set_excluded_sources(excluded)

    def reconfigure_all(self, cameras: dict[str, Any]) -> None:
        """Reconcile running cameras with the latest settings map."""

        runtime = self._settings_store.get()
        with self._lock:
            for cam_id in list(self._cameras):
                if cam_id not in cameras:
                    cam = self._cameras.pop(cam_id)
                    cam.stop()
                    self._camera_infos.pop(cam_id, None)
                    LOG.info("Removed camera %s", cam_id)

            for cam_id, cam_data in cameras.items():
                cam = self._cameras.get(cam_id)
                if cam is None:
                    cam = self._create_source(cam_id, cam_data, runtime.motion)
                    if self._started and cam_data.enabled:
                        cam.start()
                    LOG.info("Added camera %s: %s", cam_id, cam_data.name)
                    continue

                settings_changed = cam.settings != cam_data
                motion_changed = cam.motion_settings != runtime.motion
                if settings_changed:
                    cam.reconfigure(cam_data, runtime.motion)
                elif motion_changed:
                    cam.reconfigure_motion(runtime.motion)
                # Update the immutable CameraInfo snapshot used by status/API
                # and by the capture source itself (type/source/backend/name).
                updated_info = CameraInfo(
                    id=cam_id,
                    name=cam_data.name,
                    type=CameraType(cam_data.type),
                    source=cam_data.source,
                    backend=CameraBackend(cam_data.backend),
                    enabled=cam_data.enabled,
                    width=cam_data.width,
                    height=cam_data.height,
                    fps=cam_data.fps,
                    metadata=cam_data.metadata,
                )
                cam.update_info(updated_info)
                self._camera_infos[cam_id] = updated_info
                if self._started:
                    if cam_data.enabled and not cam.running:
                        cam.start()
                    elif not cam_data.enabled and cam.running:
                        cam.stop()
            self._reindex_cameras()

    def start_all(self) -> None:
        with self._lock:
            for cam in self._cameras.values():
                if cam.info.enabled:
                    cam.start()
            self._started = True
        self._start_health_check()

    def stop_all(self) -> None:
        with self._lock:
            for cam in self._cameras.values():
                try:
                    cam.stop()
                except Exception:
                    LOG.exception("Failed to stop camera %s", cam.info.id)
            self._started = False
            self._restart_state.clear()
        self._stop_health_check()

    def add_camera(
        self,
        name: str,
        type: CameraType,
        source: str,
        backend: CameraBackend = CameraBackend.AUTO,
        settings: Optional[CameraSettings] = None,
        **kwargs
    ) -> str:
        cam_id = str(uuid.uuid4())[:8]
        info = CameraInfo(
            id=cam_id,
            name=name,
            type=type,
            source=source,
            backend=backend,
            **kwargs
        )
        if settings is None:
            # Build settings from keyword arguments (legacy callers).
            settings = CameraSettings(
                name=name,
                source=source,
                backend=backend.value,
                width=kwargs.get("width", 1280),
                height=kwargs.get("height", 720),
                fps=kwargs.get("fps", 15),
                enabled=kwargs.get("enabled", True),
                group_id=kwargs.get("group_id"),
                profile_id=kwargs.get("profile_id"),
                fourcc=kwargs.get("fourcc", "MJPG"),
                stream_fps=kwargs.get("stream_fps", 10),
                jpeg_quality=kwargs.get("jpeg_quality", 70),
                low_stream_width=kwargs.get("low_stream_width", 640),
                low_stream_fps=kwargs.get("low_stream_fps", 5),
                low_stream_quality=kwargs.get("low_stream_quality", 55),
                snapshot_quality=kwargs.get("snapshot_quality", 90),
                brightness=kwargs.get("brightness", 100),
                auto_fallback=kwargs.get("auto_fallback", True),
                onvif_config=kwargs.get("onvif_config"),
                ptz_presets=kwargs.get("ptz_presets", []),
                audio_enabled=kwargs.get("audio_enabled", False),
                audio_device=kwargs.get("audio_device", ""),
                audio_gain_db=kwargs.get("audio_gain_db", 0.0),
                recording_enabled=kwargs.get("recording_enabled", True),
                motion_enabled=kwargs.get("motion_enabled", True),
                ai_detection_enabled=kwargs.get("ai_detection_enabled", False),
                ai_model=kwargs.get("ai_model", "yolov8n"),
                detection_zones=kwargs.get("detection_zones", []),
                privacy_zones=kwargs.get("privacy_zones", []),
            )
        else:
            settings = settings.model_copy(
                update={
                    "id": cam_id,
                    "name": name,
                    "source": source,
                    "backend": backend.value,
                }
            )
        motion = self._settings_store.get().motion

        source_obj = create_camera_source(info, settings, motion)
        source_obj.attach(self._recorder_for(cam_id), self._on_video)

        with self._lock:
            self._cameras[cam_id] = source_obj
            self._camera_infos[cam_id] = info

        self._persist_camera(cam_id, info, settings)
        self._reindex_cameras()
        if self._started and info.enabled:
            source_obj.start()

        LOG.info("Added camera %s: %s (%s)", cam_id, name, type.value)
        return cam_id

    def remove_camera(self, cam_id: str) -> bool:
        with self._lock:
            cam = self._cameras.pop(cam_id, None)
            info = self._camera_infos.pop(cam_id, None)
        if cam:
            cam.stop()
            self._delete_camera(cam_id)
            self._reindex_cameras()
            LOG.info("Removed camera %s", cam_id)
            return True
        return False

    def get_camera(self, cam_id: str) -> Optional[CameraSource]:
        with self._lock:
            return self._cameras.get(cam_id)

    def list_cameras(self) -> list[CameraInfo]:
        with self._lock:
            return list(self._camera_infos.values())

    def get_camera_status(self, cam_id: str) -> Optional[dict]:
        cam = self.get_camera(cam_id)
        if cam:
            return cam.status()
        return None

    def get_all_status(self) -> list[dict]:
        with self._lock:
            statuses: list[dict] = []
            for cam_id, cam in self._cameras.items():
                try:
                    status = cam.status()
                except Exception:
                    LOG.exception("Failed to read status for camera %s", cam_id)
                    status = {
                        "camera_id": cam_id,
                        "online": False,
                        "running": False,
                        "error": "Status unavailable",
                    }
                status["id"] = cam_id
                statuses.append(status)
            return statuses

    def get_all_metrics(self, include_history: bool = False) -> list[dict]:
        """Return per-camera resource metrics for dashboards and monitoring."""

        metrics: list[dict] = []
        for status in self.get_all_status():
            resources = status.get("resources", {})
            item = {
                "id": status.get("id"),
                "camera_id": status.get("id"),
                "name": status.get("name", status.get("id")),
                "online": bool(status.get("online")),
                "enabled": bool(status.get("enabled", True)),
                "fps": status.get("fps", 0.0),
                "fps_target": status.get("fps_target", 0),
                "frames_read": status.get("frames_read", 0),
                "reconnects": status.get("reconnects", 0),
                "last_frame_age_s": status.get("last_frame_age_s"),
                "error": status.get("error", ""),
                "resources": resources,
                "errors": status.get("errors", {}),
            }
            if include_history:
                cam = self.get_camera(str(item["id"]))
                item["history"] = cam.metrics_history() if cam is not None else []
            metrics.append(item)
        return metrics

    def resource_summary(self) -> dict:
        metrics = self.get_all_metrics()
        return {
            "camera_count": len(metrics),
            "online": sum(1 for item in metrics if item["online"]),
            "offline": sum(1 for item in metrics if not item["online"]),
            "cpu_percent_total": round(
                sum(float(item["resources"].get("cpu_percent", 0.0) or 0.0) for item in metrics),
                1,
            ),
            "memory_bytes_total": sum(
                int(item["resources"].get("memory_bytes", 0) or 0) for item in metrics
            ),
            "cameras": metrics,
        }

    def restart_camera(self, cam_id: str) -> bool:
        cam = self.get_camera(cam_id)
        if cam:
            cam.restart()
            return True
        return False

    def apply_profile(self, cam_id: str, profile_id: str) -> bool:
        profile = self._profiles.get(profile_id)
        if not profile:
            return False
        cam = self.get_camera(cam_id)
        if not cam:
            return False

        settings = cam.settings
        settings.width = profile.width
        settings.height = profile.height
        settings.fps = profile.fps
        settings.stream_fps = profile.stream_fps
        settings.jpeg_quality = profile.jpeg_quality
        settings.low_stream_width = profile.low_stream_width
        settings.low_stream_fps = profile.low_stream_fps
        settings.low_stream_quality = profile.low_stream_quality
        settings.brightness = profile.brightness
        settings.night_vision_enabled = profile.night_vision_enabled
        settings.night_vision_mode = profile.night_vision_mode
        settings.night_vision_strength = profile.night_vision_strength
        settings.night_vision_threshold = profile.night_vision_threshold

        cam.reconfigure(settings)
        self._persist_camera(cam_id, self._camera_infos[cam_id], settings)
        return True

    def discover_local_cameras(self, backend: str = "auto") -> list[CameraInfo]:
        label = backend.value if isinstance(backend, CameraBackend) else backend
        try:
            devices, error = enumerate_camera_devices(label)
        except Exception as exc:
            LOG.exception("Local camera discovery failed")
            return []
        if error:
            LOG.warning("Local camera discovery: %s", error)

        return [
            CameraInfo(
                id=f"local_{d.index}",
                name=d.name,
                type=CameraType.LOCAL,
                source=str(d.index),
                backend=CameraBackend(d.backend),
                metadata={
                    "path": d.path,
                    "vid": d.vid,
                    "pid": d.pid,
                    "kind": d.kind,
                }
            )
            for d in devices
        ]

    def discover_onvif_cameras(self, timeout: float = 5.0) -> list[OnvifDevice]:
        """Discover ONVIF cameras on the network using WS-Discovery."""
        devices = []
        try:
            from wsdiscovery.discovery import ThreadedWSDiscovery as WSDiscovery
            from wsdiscovery import QName, Scope
        except ImportError:
            LOG.warning("wsdiscovery not available, ONVIF discovery disabled")
            return devices

        wsd = WSDiscovery()
        try:
            wsd.start()
        except Exception as exc:
            LOG.exception("Could not start ONVIF discovery: %s", exc)
            return devices
        try:
            try:
                services = wsd.searchServices(
                    types=[QName("http://www.onvif.org/ver10/device/wsdl", "Device")],
                    scopes=None,
                    timeout=timeout
                )
            except Exception as exc:
                LOG.exception("ONVIF WS-Discovery search failed: %s", exc)
                return devices
            for service in services:
                xaddr = service.getXAddrs()[0] if service.getXAddrs() else ""
                try:
                    from onvif import ONVIFCamera
                    parsed = urlparse(xaddr)
                    cam = ONVIFCamera(
                        parsed.hostname,
                        parsed.port or 80,
                        "", "",  # Will use anonymous
                        wsdl_dir=None
                    )
                    info = cam.devicemgmt.GetDeviceInformation()
                    profiles = cam.media.GetProfiles()
                    ptz_support = False
                    try:
                        cam.ptz.GetConfigurations()
                        ptz_support = True
                    except Exception:
                        pass

                    devices.append(OnvifDevice(
                        address=parsed.hostname,
                        port=parsed.port or 80,
                        username="",
                        password="",
                        name=info.Name or f"ONVIF Camera {parsed.hostname}",
                        manufacturer=info.Manufacturer,
                        model=info.Model,
                        firmware=info.FirmwareVersion,
                        serial=info.SerialNumber,
                        profiles=[{"token": p.token, "name": p.Name} for p in profiles],
                        ptz_support=ptz_support,
                        xaddr=xaddr,
                    ))
                except Exception as exc:
                    LOG.debug("Failed to query ONVIF device %s: %s", xaddr, exc)
        finally:
            try:
                wsd.stop()
            except Exception:
                LOG.debug("ONVIF discovery shutdown failed", exc_info=True)

        return devices

    def test_camera_source(self, type: CameraType, source: str, backend: CameraBackend = CameraBackend.AUTO) -> dict:
        """Test a camera source and return status.

        The temporary source is always released, including when opening the
        device or reading the test frame raises an exception.
        """

        if type not in (CameraType.LOCAL, CameraType.IP):
            return {"ok": False, "error": "Unsupported camera type for testing"}

        if type == CameraType.LOCAL:
            try:
                idx = parse_camera_source(source)
                if isinstance(idx, int):
                    candidates = available_camera_indices(backend.value if backend != CameraBackend.AUTO else "dshow")
                    if idx not in candidates:
                        return {"ok": False, "error": f"Source {idx} not detected. Available: {candidates}"}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

        info = CameraInfo(
            id="test",
            name="Test IP Camera" if type == CameraType.IP else "Test Camera",
            type=type,
            source=source,
            backend=backend,
        )
        settings = CameraSettings(source=source, backend=backend.value)
        test_cam = None
        try:
            test_cam = create_camera_source(info, settings, MotionSettings())
            if test_cam._open_capture():
                message = (
                    "RTSP/HTTP stream opened successfully"
                    if type == CameraType.IP
                    else "Camera opened successfully"
                )
                return {"ok": True, "message": message}
            return {"ok": False, "error": test_cam._error or "Failed to open"}
        except Exception as exc:
            LOG.exception("Camera source test failed for %s", source)
            return {"ok": False, "error": str(exc)}
        finally:
            if test_cam is not None:
                try:
                    test_cam.stop()
                except Exception:
                    LOG.debug("Failed to release test camera", exc_info=True)

    def _persist_camera(self, cam_id: str, info: CameraInfo, settings: CameraSettings) -> None:
        runtime = self._settings_store.get()
        data = runtime.model_dump()
        if "cameras" not in data:
            data["cameras"] = {}
        # Store all CameraV3Settings fields
        cam_dict = settings.model_dump()
        cam_dict["id"] = info.id
        cam_dict["type"] = info.type.value
        cam_dict["backend"] = info.backend.value
        cam_dict["metadata"] = info.metadata
        data["cameras"][cam_id] = cam_dict
        self._settings_store.update({"cameras": data["cameras"]}, replace={"cameras"})

    def _delete_camera(self, cam_id: str) -> None:
        runtime = self._settings_store.get()
        data = runtime.model_dump()
        if "cameras" in data and cam_id in data["cameras"]:
            del data["cameras"][cam_id]
            self._settings_store.update({"cameras": data["cameras"]}, replace={"cameras"})

    def _start_health_check(self) -> None:
        self._health_stop.clear()
        self._health_check_thread = threading.Thread(target=self._health_check_loop, daemon=True)
        self._health_check_thread.start()

    def _stop_health_check(self) -> None:
        self._health_stop.set()
        if self._health_check_thread:
            self._health_check_thread.join(timeout=5)

    def _health_check_loop(self) -> None:
        while not self._health_stop.is_set():
            time.sleep(30)
            if self._health_stop.is_set():
                break
            with self._lock:
                cameras = list(self._cameras.items())
            now = time.monotonic()
            for cam_id, cam in cameras:
                try:
                    status = cam.status()
                except Exception:
                    LOG.exception("Health check failed for camera %s", cam_id)
                    continue
                if status.get("online") or not cam.info.enabled:
                    self._restart_state.pop(cam_id, None)
                    continue
                last_attempt, delay = self._restart_state.get(cam_id, (0.0, 30.0))
                if now - last_attempt < delay:
                    continue
                LOG.warning(
                    "Camera %s is offline; restart attempt (next retry in %.0fs)",
                    cam_id,
                    min(delay * 2, 300.0),
                )
                try:
                    cam.restart()
                except Exception:
                    LOG.exception("Failed to restart camera %s", cam_id)
                self._restart_state[cam_id] = (now, min(delay * 2, 300.0))

    def get_groups(self) -> list[CameraGroup]:
        return list(self._groups.values())

    def get_profiles(self) -> list[CameraProfile]:
        return list(self._profiles.values())

    def get_camera_info(self, cam_id: str) -> Optional[CameraInfo]:
        with self._lock:
            return self._camera_infos.get(cam_id)

    def update_camera(self, cam_id: str, patch: dict[str, Any]) -> bool:
        """Update camera settings and persist."""
        cam = self.get_camera(cam_id)
        if not cam:
            return False

        settings = cam.settings
        for key, value in patch.items():
            if hasattr(settings, key):
                setattr(settings, key, value)

        cam.reconfigure(settings)
        self._persist_camera(cam_id, self._camera_infos[cam_id], settings)
        return True

    def add_group(self, group: CameraGroupSettings) -> str:
        self._groups[group.id] = CameraGroup(
            id=group.id, name=group.name, description=group.description, camera_ids=group.camera_ids
        )
        groups = {g.id: g.__dict__ for g in self._groups.values()}
        self._settings_store.update({"groups": groups}, replace={"groups"})
        return group.id

    def update_group(self, group_id: str, patch: dict[str, Any]) -> bool:
        group = self._groups.get(group_id)
        if not group:
            return False
        for key, value in patch.items():
            if hasattr(group, key):
                setattr(group, key, value)
        groups = {g.id: g.__dict__ for g in self._groups.values()}
        self._settings_store.update({"groups": groups}, replace={"groups"})
        return True

    def delete_group(self, group_id: str) -> bool:
        if group_id not in self._groups:
            return False
        del self._groups[group_id]
        groups = {g.id: g.__dict__ for g in self._groups.values()}
        self._settings_store.update({"groups": groups}, replace={"groups"})
        return True

    def add_profile(self, profile: CameraProfileSettings) -> str:
        self._profiles[profile.id] = CameraProfile(
            id=profile.id, name=profile.name,
            width=profile.width, height=profile.height, fps=profile.fps,
            stream_fps=profile.stream_fps, jpeg_quality=profile.jpeg_quality,
            low_stream_width=profile.low_stream_width, low_stream_fps=profile.low_stream_fps,
            low_stream_quality=profile.low_stream_quality, brightness=profile.brightness,
            night_vision_enabled=profile.night_vision_enabled,
            night_vision_mode=profile.night_vision_mode,
            night_vision_strength=profile.night_vision_strength,
            night_vision_threshold=profile.night_vision_threshold,
        )
        profiles = {p.id: p.__dict__ for p in self._profiles.values()}
        self._settings_store.update({"profiles": profiles}, replace={"profiles"})
        return profile.id

    def update_profile(self, profile_id: str, patch: dict[str, Any]) -> bool:
        profile = self._profiles.get(profile_id)
        if not profile:
            return False
        for key, value in patch.items():
            if hasattr(profile, key):
                setattr(profile, key, value)
        profiles = {p.id: p.__dict__ for p in self._profiles.values()}
        self._settings_store.update({"profiles": profiles}, replace={"profiles"})
        return True

    def delete_profile(self, profile_id: str) -> bool:
        if profile_id not in self._profiles:
            return False
        del self._profiles[profile_id]
        profiles = {p.id: p.__dict__ for p in self._profiles.values()}
        self._settings_store.update({"profiles": profiles}, replace={"profiles"})
        return True


class SetupWizard:
    """First-run multi-camera setup wizard."""

    def __init__(
        self,
        multi_cam: MultiCameraManager,
        settings_store: SettingsStore,
        security: Any = None,
    ) -> None:
        self._multi_cam = multi_cam
        self._settings_store = settings_store
        self._security = security
        self._step = 0
        self._total_steps = 11
        self._data = {}
        self._completed = False

    @property
    def step(self) -> int:
        return self._step

    @property
    def total_steps(self) -> int:
        return self._total_steps

    @property
    def progress(self) -> float:
        return (self._step / self._total_steps) * 100 if self._total_steps > 0 else 0

    @property
    def is_completed(self) -> bool:
        return self._completed

    def get_step_info(self, step: int) -> dict:
        steps = {
            1: {"title": "Welcome", "description": "Welcome to Lycandrone Server v3 setup"},
            2: {"title": "Admin Account", "description": "Create your administrator account"},
            3: {"title": "Network & HTTPS", "description": "Configure network access and SSL"},
            4: {"title": "Camera Discovery", "description": "Find and select cameras"},
            5: {"title": "Camera Configuration", "description": "Name, position, and settings per camera"},
            6: {"title": "Audio Setup", "description": "Configure microphones per camera"},
            7: {"title": "Recording & Storage", "description": "Recording modes, retention, and paths"},
            8: {"title": "Motion & AI Detection", "description": "Motion sensitivity and AI object detection"},
            9: {"title": "Alerts & Notifications", "description": "Telegram, email, webhooks, push"},
            10: {"title": "Cloud Backup", "description": "S3, FTP, WebDAV backup configuration"},
            11: {"title": "Summary & Apply", "description": "Review and apply all settings"},
        }
        return steps.get(step, {"title": "Unknown", "description": ""})

    def submit_step(self, step: int, data: dict) -> dict:
        if not isinstance(data, dict):
            return {"ok": False, "error": "Step data must be an object"}
        if step < 1 or step > self._total_steps:
            return {"ok": False, "error": f"Invalid step {step}"}
        if step > self._step + 1:
            return {"ok": False, "error": f"Complete step {self._step + 1} first"}

        validators = {
            2: self._validate_admin,
            3: self._validate_network,
            4: self._validate_cameras,
            5: self._validate_camera_config,
            7: self._validate_recording,
            8: self._validate_motion,
            9: self._validate_alerts,
            10: self._validate_backup,
        }

        if step in validators:
            result = validators[step](data)
            if not result.get("ok"):
                return result

        # Allow re-submitting earlier steps (for example after a page reload)
        # without moving the wizard backwards.
        self._data[step] = data
        self._step = max(self._step, step)
        return {"ok": True, "step": self._step, "progress": self.progress}

    def _validate_admin(self, data: dict) -> dict:
        if not data.get("username") or not data.get("password"):
            return {"ok": False, "error": "Username and password required"}
        if len(data["password"]) < 10:
            return {"ok": False, "error": "Password must be at least 10 characters"}
        if not any(c.isalpha() for c in data["password"]) or not any(c.isdigit() for c in data["password"]):
            return {"ok": False, "error": "Password must contain letters and numbers"}
        if data.get("password") != data.get("confirm"):
            return {"ok": False, "error": "Passwords do not match"}
        return {"ok": True}

    def _validate_network(self, data: dict) -> dict:
        try:
            port = int(data.get("port", 8080))
        except (TypeError, ValueError):
            return {"ok": False, "error": "Invalid port number"}
        if port < 1 or port > 65535:
            return {"ok": False, "error": "Invalid port number"}
        return {"ok": True}

    def _validate_cameras(self, data: dict) -> dict:
        cameras = data.get("cameras", [])
        if not cameras:
            return {"ok": False, "error": "At least one camera is required"}
        for i, cam in enumerate(cameras):
            if not cam.get("name"):
                return {"ok": False, "error": f"Camera {i+1} needs a name"}
            if not cam.get("source"):
                return {"ok": False, "error": f"Camera {i+1} needs a source"}
        return {"ok": True}

    def _validate_camera_config(self, data: dict) -> dict:
        return {"ok": True}

    def _validate_recording(self, data: dict) -> dict:
        mode = data.get("rec_mode", data.get("mode", "motion"))
        if mode not in ("off", "motion", "continuous"):
            return {"ok": False, "error": "Invalid recording mode"}
        return {"ok": True}

    def _validate_motion(self, data: dict) -> dict:
        try:
            sensitivity = int(data.get("motion_sensitivity", data.get("sensitivity", 50)))
        except (TypeError, ValueError):
            return {"ok": False, "error": "Sensitivity must be 1-100"}
        if sensitivity < 1 or sensitivity > 100:
            return {"ok": False, "error": "Sensitivity must be 1-100"}
        return {"ok": True}

    def _validate_alerts(self, data: dict) -> dict:
        return {"ok": True}

    def _validate_backup(self, data: dict) -> dict:
        return {"ok": True}

    def complete(self) -> dict:
        if self._step < self._total_steps:
            return {"ok": False, "error": "Not all steps completed"}

        try:
            user = self._apply_all_settings()
            self._completed = True
            return {"ok": True, "redirect": "/dashboard", "user_id": user.id}
        except Exception as exc:
            LOG.exception("Setup wizard completion failed")
            return {"ok": False, "error": str(exc)}

    def _apply_all_settings(self) -> Any:
        admin_data = self._data.get(2, {})
        camera_data = self._data.get(4, {})
        camera_config = self._data.get(5, {}).get("configs", {})
        audio_data = self._data.get(6, {})
        recording_data = self._data.get(7, {})
        motion_data = self._data.get(8, {})
        alerts_data = self._data.get(9, {})
        backup_data = self._data.get(10, {})

        if self._security is None:
            raise RuntimeError("Setup wizard requires the security service")
        if not admin_data.get("username") or not admin_data.get("password"):
            raise RuntimeError("Administrator account is incomplete")

        cameras = camera_data.get("cameras", [])
        if not isinstance(cameras, list) or not cameras:
            raise RuntimeError("At least one camera is required")

        seen_sources: set[tuple[str, str]] = set()
        for cam in cameras:
            key = (str(cam.get("type", "local")), str(cam.get("source", "")))
            if key in seen_sources:
                raise RuntimeError(f"Duplicate camera source: {key[0]}:{key[1]}")
            seen_sources.add(key)

        ai_enabled_default = _checked(motion_data, "ai_enabled")
        ai_model_default = str(motion_data.get("ai_model") or "yolov8n")

        # Validate every camera before adding any of them so a bad entry does
        # not leave the wizard half-applied.
        camera_settings: list[CameraSettings] = []
        for index, cam in enumerate(cameras, start=1):
            cfg = camera_config.get(cam.get("id"), {}) if isinstance(camera_config, dict) else {}
            cam_type = str(cam.get("type", "local"))
            if cam_type not in {"local", "ip", "virtual"}:
                cam_type = "virtual" if cam_type == "composite" else "local"
            settings = CameraSettings(
                name=_camera_name(
                    cfg.get("name") or cam.get("name"), f"Camera {index}"
                ),
                type=cam_type,
                source=str(cam.get("source", "0")),
                backend=str(cam.get("backend", "auto")),
                width=_as_int(cfg.get("width"), _as_int(cam.get("width"), 1280)),
                height=_as_int(cfg.get("height"), _as_int(cam.get("height"), 720)),
                fps=_as_int(cfg.get("fps"), _as_int(cam.get("fps"), 15)),
                stream_fps=_as_int(cfg.get("stream_fps"), 10),
                jpeg_quality=_as_int(cfg.get("jpeg_quality"), 70),
                low_stream_width=_as_int(cfg.get("low_stream_width"), 640),
                recording_enabled=(
                    _checked(cfg, "recording_enabled")
                    if "recording_enabled" in cfg
                    else True
                ),
                motion_enabled=(
                    _checked(cfg, "motion_enabled") if "motion_enabled" in cfg else True
                ),
                ai_detection_enabled=(
                    _checked(cfg, "ai_detection_enabled")
                    if "ai_detection_enabled" in cfg
                    else ai_enabled_default
                ),
                ai_model=ai_model_default,
            )
            camera_settings.append(settings)

        # Add cameras before creating the admin user: if a camera fails, the
        # one-time setup token stays valid and the wizard can be retried.
        for settings in camera_settings:
            self._multi_cam.add_camera(
                name=settings.name,
                type=CameraType(settings.type),
                source=settings.source,
                backend=CameraBackend(settings.backend),
                settings=settings,
            )

        audio = {
            "enabled": _checked(audio_data, "audio_enabled"),
            "live_enabled": (
                _checked(audio_data, "audio_live") if "audio_live" in audio_data else True
            ),
            "device": str(audio_data.get("audio_device", "")),
            "gain_db": _as_float(audio_data.get("audio_gain"), 0.0),
        }
        recording = {
            "mode": recording_data.get("rec_mode")
            or recording_data.get("mode")
            or "motion",
            "fps": _as_int(
                recording_data.get("rec_fps", recording_data.get("fps")), 12
            ),
            "segment_minutes": _as_int(
                recording_data.get("segment_min", recording_data.get("segment_minutes")),
                10,
            ),
            "retention_days": _as_int(recording_data.get("retention_days"), 14),
            "event_retention_days": _as_int(
                recording_data.get(
                    "event_retention", recording_data.get("event_retention_days")
                ),
                90,
            ),
            "max_storage_gb": _as_float(
                recording_data.get(
                    "max_storage", recording_data.get("max_storage_gb")
                ),
                50.0,
            ),
            "directory": str(
                recording_data.get("rec_dir", recording_data.get("directory", ""))
            ),
        }
        motion = {
            "enabled": (
                _checked(motion_data, "motion_enabled")
                if "motion_enabled" in motion_data
                else True
            ),
            "sensitivity": _as_int(
                motion_data.get("motion_sensitivity", motion_data.get("sensitivity")),
                50,
            ),
            "min_area_percent": _as_float(
                motion_data.get("min_area", motion_data.get("min_area_percent")),
                0.6,
            ),
            "cooldown_seconds": _as_int(
                motion_data.get("cooldown", motion_data.get("cooldown_seconds")), 10
            ),
            "post_roll_seconds": _as_int(
                motion_data.get("post_roll", motion_data.get("post_roll_seconds")), 5
            ),
            "save_snapshots": (
                _checked(motion_data, "save_snapshots")
                if "save_snapshots" in motion_data
                else True
            ),
        }
        alerts = {
            "telegram_enabled": _checked(alerts_data, "telegram_enabled"),
            "telegram_token": str(alerts_data.get("telegram_token", "")),
            "telegram_chat_id": str(alerts_data.get("telegram_chat_id", "")),
            "email_enabled": _checked(alerts_data, "email_enabled"),
            "smtp_host": str(alerts_data.get("smtp_host", "")),
            "smtp_port": _as_int(alerts_data.get("smtp_port"), 587),
            "smtp_user": str(alerts_data.get("smtp_user", "")),
            "smtp_password": str(alerts_data.get("smtp_password", "")),
            "smtp_from": str(alerts_data.get("smtp_from", "")),
            "smtp_to": str(alerts_data.get("smtp_to", "")),
            "smtp_security": "ssl" if _checked(alerts_data, "smtp_ssl") else "starttls",
            "attach_snapshot": (
                _checked(alerts_data, "attach_snapshot")
                if "attach_snapshot" in alerts_data
                else True
            ),
        }
        self._settings_store.update(
            {
                "audio": audio,
                "recording": recording,
                "motion": motion,
                "alerts": alerts,
            }
        )

        if _checked(backup_data, "backup_enabled"):
            backup_type = str(backup_data.get("backup_type", "s3"))
            if backup_type == "ftp":
                config = {
                    "host": str(backup_data.get("ftp_host", "")),
                    "port": _as_int(backup_data.get("ftp_port"), 21),
                    "user": str(backup_data.get("ftp_user", "")),
                    "password": str(backup_data.get("ftp_pass", "")),
                    "remote_dir": str(backup_data.get("ftp_remote", "/lycandrone")),
                    "tls": _checked(backup_data, "ftp_tls"),
                }
            elif backup_type == "webdav":
                config = {
                    "url": str(backup_data.get("webdav_url", "")),
                    "remote_path": str(backup_data.get("webdav_remote", "/lycandrone")),
                    "username": str(backup_data.get("webdav_user", "")),
                    "password": str(backup_data.get("webdav_pass", "")),
                }
            else:
                backup_type = "s3"
                config = {
                    "endpoint": str(backup_data.get("s3_endpoint", "")),
                    "region": str(backup_data.get("s3_region", "")),
                    "bucket": str(backup_data.get("s3_bucket", "")),
                    "prefix": str(backup_data.get("s3_prefix", "")),
                    "access_key": str(backup_data.get("s3_access_key", "")),
                    "secret_key": str(backup_data.get("s3_secret_key", "")),
                }
            filters: dict[str, Any] = {}
            if _checked(backup_data, "backup_events_only"):
                filters["events_only"] = True
            if _checked(backup_data, "backup_max_age"):
                filters["max_age_days"] = _as_int(
                    backup_data.get("backup_max_age_days"), 30
                )
            bandwidth = _as_int(backup_data.get("backup_bandwidth"), 0)
            entry = CloudBackupSettings(
                type=backup_type,
                config=config,
                schedule_cron=str(backup_data.get("backup_schedule") or "0 3 * * *"),
                filters=filters,
                bandwidth_limit_kbps=bandwidth or None,
                enabled=True,
            )
            self._settings_store.update(
                {"backup": {entry.id: entry.model_dump()}}, replace={"backup"}
            )

        webhook_url = str(alerts_data.get("webhook_url", "")).strip()
        if _checked(alerts_data, "webhook_enabled") and webhook_url:
            webhook = WebhookSettings(
                name="Setup webhook",
                url=webhook_url,
                events=["motion"],
                secret=str(alerts_data.get("webhook_secret", "")),
                enabled=True,
            )
            self._settings_store.update(
                {"webhooks": {webhook.id: webhook.model_dump()}}, replace={"webhooks"}
            )

        # Create the administrator last so a failure above does not consume the
        # one-time setup token.
        return self._security.create_user(
            admin_data["username"],
            admin_data["password"],
            role="admin",
            must_be_first=True,
        )

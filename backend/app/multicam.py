"""Multi-camera manager for Lycandrone v3.

Manages multiple camera sources, ONVIF discovery, camera groups, profiles,
and the first-run setup wizard.
"""

from __future__ import annotations

import logging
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
    RuntimeSettings,
    SettingsStore,
    default_settings,
)
from .utils import get_lan_ip, parse_camera_source, utcnow

LOG = logging.getLogger("laptopcctv.multicam")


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

        if runtime.groups:
            for grp_id, grp_data in runtime.groups.items():
                self._groups[grp_id] = CameraGroup(
                    id=grp_id, name=grp_data.name, description=grp_data.description,
                    camera_ids=grp_data.camera_ids
                )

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
        """Only the primary camera feeds the single recording pipeline."""

        if self._recorder is None:
            return None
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
                # Update the immutable CameraInfo snapshot used by status/API.
                self._camera_infos[cam_id] = CameraInfo(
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
                if self._started:
                    if cam_data.enabled and not cam.running:
                        cam.start()
                    elif not cam_data.enabled and cam.running:
                        cam.stop()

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
                cam.stop()
            self._started = False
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
        source_obj.attach(self._recorder, self._on_video)

        with self._lock:
            self._cameras[cam_id] = source_obj
            self._camera_infos[cam_id] = info

        self._persist_camera(cam_id, info, settings)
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
                status = cam.status()
                status["id"] = cam_id
                statuses.append(status)
            return statuses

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

        cam.reconfigure(settings)
        self._persist_camera(cam_id, self._camera_infos[cam_id], settings)
        return True

    def discover_local_cameras(self, backend: str = "auto") -> list[CameraInfo]:
        label = backend.value if isinstance(backend, CameraBackend) else backend
        devices, error = enumerate_camera_devices(label)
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
        wsd.start()
        try:
            services = wsd.searchServices(
                types=[QName("http://www.onvif.org/ver10/device/wsdl", "Device")],
                scopes=None,
                timeout=timeout
            )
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
            wsd.stop()

        return devices

    def test_camera_source(self, type: CameraType, source: str, backend: CameraBackend = CameraBackend.AUTO) -> dict:
        """Test a camera source and return status."""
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
                id="test", name="Test Camera", type=type, source=source, backend=backend
            )
            settings = CameraSettings(source=source, backend=backend.value)
            motion = MotionSettings()
            test_cam = create_camera_source(info, settings, motion)
            if test_cam._open_capture():
                test_cam.stop()
                return {"ok": True, "message": "Camera opened successfully"}
            return {"ok": False, "error": test_cam._error or "Failed to open"}

        elif type == CameraType.IP:
            info = CameraInfo(
                id="test", name="Test IP Camera", type=type, source=source, backend=backend
            )
            settings = CameraSettings(source=source, backend=backend.value)
            motion = MotionSettings()
            test_cam = create_camera_source(info, settings, motion)
            if test_cam._open_capture():
                test_cam.stop()
                return {"ok": True, "message": "RTSP/HTTP stream opened successfully"}
            return {"ok": False, "error": test_cam._error or "Failed to open stream"}

        return {"ok": False, "error": "Unsupported camera type for testing"}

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
                for cam_id, cam in self._cameras.items():
                    status = cam.status()
                    if not status.get("online") and cam.info.enabled:
                        LOG.warning("Camera %s is offline, attempting restart", cam_id)
                        cam.restart()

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
            low_stream_quality=profile.low_stream_quality, brightness=profile.brightness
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
        if step != self._step + 1:
            return {"ok": False, "error": f"Expected step {self._step + 1}, got {step}"}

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

        self._data[step] = data
        self._step = step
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
        port = data.get("port", 8080)
        if not isinstance(port, int) or port < 1 or port > 65535:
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
        mode = data.get("mode", "motion")
        if mode not in ("off", "motion", "continuous"):
            return {"ok": False, "error": "Invalid recording mode"}
        return {"ok": True}

    def _validate_motion(self, data: dict) -> dict:
        sensitivity = data.get("sensitivity", 50)
        if not isinstance(sensitivity, int) or sensitivity < 1 or sensitivity > 100:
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
            self._apply_all_settings()
            self._completed = True
            return {"ok": True, "redirect": "/dashboard"}
        except Exception as exc:
            LOG.exception("Setup wizard completion failed")
            return {"ok": False, "error": str(exc)}

    def _apply_all_settings(self) -> None:
        admin_data = self._data.get(2, {})
        network_data = self._data.get(3, {})
        camera_data = self._data.get(4, {})
        camera_config = self._data.get(5, {})
        recording_data = self._data.get(7, {})
        motion_data = self._data.get(8, {})
        alerts_data = self._data.get(9, {})
        backup_data = self._data.get(10, {})

        if self._security is None:
            raise RuntimeError("Setup wizard requires the security service")

        self._security.create_user(
            admin_data["username"],
            admin_data["password"],
            role="admin",
            must_be_first=True,
        )

        cameras = camera_data.get("cameras", [])
        for cam in cameras:
            cam_type = CameraType(cam.get("type", "local"))
            self._multi_cam.add_camera(
                name=cam["name"],
                type=cam_type,
                source=cam["source"],
                backend=CameraBackend(cam.get("backend", "auto")),
                width=cam.get("width", 1280),
                height=cam.get("height", 720),
                fps=cam.get("fps", 15),
            )

        runtime_updates: dict[str, Any] = {}
        if recording_data:
            runtime_updates["recording"] = recording_data
        if motion_data:
            runtime_updates["motion"] = motion_data
        if alerts_data:
            runtime_updates["alerts"] = alerts_data
        if backup_data:
            runtime_updates["backup"] = backup_data
        if runtime_updates:
            self._settings_store.update(runtime_updates)
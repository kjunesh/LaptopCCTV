"""ONVIF camera discovery and control for Lycandrone v3."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import urlparse

LOG = logging.getLogger("laptopcctv.onvif")

try:
    from onvif import ONVIFCamera
    from wsdiscovery.discovery import ThreadedWSDiscovery as WSDiscovery
    from wsdiscovery import QName
    ONVIF_AVAILABLE = True
except ImportError:
    ONVIF_AVAILABLE = False
    ONVIFCamera = None
    WSDiscovery = None
    QName = None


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
    capabilities: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "address": self.address,
            "port": self.port,
            "username": self.username,
            "password": self.password,
            "name": self.name,
            "manufacturer": self.manufacturer,
            "model": self.model,
            "firmware": self.firmware,
            "serial": self.serial,
            "profiles": self.profiles,
            "ptz_support": self.ptz_support,
            "xaddr": self.xaddr,
            "capabilities": self.capabilities,
        }

    @classmethod
    def from_discovery(cls, service, username: str = "", password: str = "") -> Optional["OnvifDevice"]:
        if not ONVIF_AVAILABLE:
            return None

        xaddr = service.getXAddrs()[0] if service.getXAddrs() else ""
        if not xaddr:
            return None

        parsed = urlparse(xaddr)
        try:
            cam = ONVIFCamera(
                parsed.hostname,
                parsed.port or 80,
                username, password,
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

            caps = {}
            try:
                caps = cam.devicemgmt.GetCapabilities()
            except Exception:
                pass

            return cls(
                address=parsed.hostname,
                port=parsed.port or 80,
                username=username,
                password=password,
                name=info.Name or f"ONVIF Camera {parsed.hostname}",
                manufacturer=info.Manufacturer,
                model=info.Model,
                firmware=info.FirmwareVersion,
                serial=info.SerialNumber,
                profiles=[{"token": p.token, "name": p.Name, "width": p.VideoEncoderConfiguration.Width, "height": p.VideoEncoderConfiguration.Height} for p in profiles],
                ptz_support=ptz_support,
                xaddr=xaddr,
                capabilities=caps,
            )
        except Exception as exc:
            LOG.debug("Failed to query ONVIF device %s: %s", xaddr, exc)
            return None


class OnvifDiscovery:
    """ONVIF device discovery using WS-Discovery."""

    def __init__(self, timeout: float = 5.0) -> None:
        self._timeout = timeout
        self._wsd: Optional[Any] = None
        self._lock = threading.Lock()

    def discover(self, username: str = "", password: str = "") -> list[OnvifDevice]:
        if not ONVIF_AVAILABLE:
            LOG.warning("ONVIF discovery unavailable: wsdiscovery/onvif packages not installed")
            return []

        devices = []
        with self._lock:
            self._wsd = WSDiscovery()
            self._wsd.start()
            try:
                services = self._wsd.searchServices(
                    types=[QName("http://www.onvif.org/ver10/device/wsdl", "Device")],
                    scopes=None,
                    timeout=self._timeout
                )
                for service in services:
                    device = OnvifDevice.from_discovery(service, username, password)
                    if device:
                        devices.append(device)
            finally:
                self._wsd.stop()
                self._wsd = None

        return devices


class OnvifCamera:
    """ONVIF camera control wrapper."""

    def __init__(self, device: OnvifDevice) -> None:
        if not ONVIF_AVAILABLE:
            raise RuntimeError("ONVIF packages not available")
        self._device = device
        self._cam: Optional[ONVIFCamera] = None
        self._media = None
        self._ptz = None
        self._imaging = None
        self._events = None
        self._pullpoint = None
        self._connected = False

    def connect(self) -> bool:
        try:
            self._cam = ONVIFCamera(
                self._device.address,
                self._device.port,
                self._device.username,
                self._device.password,
                wsdl_dir=None
            )
            self._media = self._cam.create_media_service()
            self._ptz = self._cam.create_ptz_service()
            self._imaging = self._cam.create_imaging_service()
            self._events = self._cam.create_events_service()
            self._connected = True
            LOG.info("Connected to ONVIF camera %s at %s:%d", self._device.name, self._device.address, self._device.port)
            return True
        except Exception as exc:
            LOG.error("Failed to connect to ONVIF camera %s: %s", self._device.name, exc)
            self._connected = False
            return False

    def disconnect(self) -> None:
        self._connected = False
        self._cam = None
        self._media = None
        self._ptz = None
        self._imaging = None
        self._events = None

    @property
    def is_connected(self) -> bool:
        return self._connected

    def get_stream_uri(self, profile_token: str, protocol: str = "RTSP") -> Optional[str]:
        if not self._connected or not self._media:
            return None
        try:
            stream_setup = {
                "Stream": "RTP-Unicast",
                "Transport": {"Protocol": protocol}
            }
            uri = self._media.GetStreamUri({"ProfileToken": profile_token, "StreamSetup": stream_setup})
            return uri.Uri
        except Exception as exc:
            LOG.error("Failed to get stream URI: %s", exc)
            return None

    def get_profiles(self) -> list[dict]:
        if not self._connected or not self._media:
            return []
        try:
            profiles = self._media.GetProfiles()
            return [
                {
                    "token": p.token,
                    "name": p.Name,
                    "width": p.VideoEncoderConfiguration.Width,
                    "height": p.VideoEncoderConfiguration.Height,
                    "fps": p.VideoEncoderConfiguration.RateControl.FrameRateLimit,
                    "encoding": p.VideoEncoderConfiguration.Encoding,
                }
                for p in profiles
            ]
        except Exception as exc:
            LOG.error("Failed to get profiles: %s", exc)
            return []

    def ptz_move(self, profile_token: str, pan: float = 0, tilt: float = 0, zoom: float = 0, speed: float = 1.0) -> bool:
        if not self._connected or not self._ptz:
            return False
        try:
            self._ptz.ContinuousMove({
                "ProfileToken": profile_token,
                "Velocity": {
                    "PanTilt": {"x": pan, "y": tilt},
                    "Zoom": {"x": zoom}
                }
            })
            return True
        except Exception as exc:
            LOG.error("PTZ move failed: %s", exc)
            return False

    def ptz_stop(self, profile_token: str) -> bool:
        if not self._connected or not self._ptz:
            return False
        try:
            self._ptz.Stop({"ProfileToken": profile_token, "PanTilt": True, "Zoom": True})
            return True
        except Exception as exc:
            LOG.error("PTZ stop failed: %s", exc)
            return False

    def ptz_goto_preset(self, profile_token: str, preset_token: str) -> bool:
        if not self._connected or not self._ptz:
            return False
        try:
            self._ptz.GotoPreset({"ProfileToken": profile_token, "PresetToken": preset_token})
            return True
        except Exception as exc:
            LOG.error("PTZ goto preset failed: %s", exc)
            return False

    def get_presets(self, profile_token: str) -> list[dict]:
        if not self._connected or not self._ptz:
            return []
        try:
            presets = self._ptz.GetPresets({"ProfileToken": profile_token})
            return [{"token": p.token, "name": p.Name} for p in presets]
        except Exception as exc:
            LOG.error("Failed to get presets: %s", exc)
            return []

    def create_preset(self, profile_token: str, name: str) -> Optional[str]:
        if not self._connected or not self._ptz:
            return None
        try:
            result = self._ptz.SetPreset({"ProfileToken": profile_token, "PresetName": name})
            return result.PresetToken
        except Exception as exc:
            LOG.error("Failed to create preset: %s", exc)
            return None

    def get_imaging_settings(self, video_source_token: str) -> dict:
        if not self._connected or not self._imaging:
            return {}
        try:
            settings = self._imaging.GetImagingSettings({"VideoSourceToken": video_source_token})
            return {
                "brightness": settings.Brightness,
                "contrast": settings.Contrast,
                "saturation": settings.ColorSaturation,
                "sharpness": settings.Sharpness,
                "focus": settings.Focus,
                "exposure": settings.Exposure,
                "white_balance": settings.WhiteBalance,
            }
        except Exception as exc:
            LOG.error("Failed to get imaging settings: %s", exc)
            return {}

    def set_imaging_settings(self, video_source_token: str, settings: dict) -> bool:
        if not self._connected or not self._imaging:
            return False
        try:
            self._imaging.SetImagingSettings({
                "VideoSourceToken": video_source_token,
                "ImagingSettings": settings,
                "ForcePersistence": True
            })
            return True
        except Exception as exc:
            LOG.error("Failed to set imaging settings: %s", exc)
            return False

    def create_pullpoint(self) -> bool:
        if not self._connected or not self._events:
            return False
        try:
            self._pullpoint = self._events.CreatePullPointSubscription({
                "InitialTerminationTime": "PT60S"
            })
            return True
        except Exception as exc:
            LOG.error("Failed to create pullpoint: %s", exc)
            return False

    def pull_messages(self, timeout: float = 5.0) -> list[dict]:
        if not self._connected or not self._pullpoint:
            return []
        try:
            messages = self._pullpoint.PullMessages({
                "Timeout": f"PT{int(timeout)}S",
                "MessageLimit": 10
            })
            return [
                {
                    "topic": msg.Topic._value_1,
                    "message": msg.Message._value_1,
                    "timestamp": msg.Message.UtcTime.isoformat() if hasattr(msg.Message, 'UtcTime') else None,
                }
                for msg in messages.NotificationMessage
            ]
        except Exception as exc:
            LOG.debug("Pull messages failed: %s", exc)
            return []

    def renew_pullpoint(self, termination_time: str = "PT60S") -> bool:
        if not self._connected or not self._pullpoint:
            return False
        try:
            self._pullpoint.Renew({"TerminationTime": termination_time})
            return True
        except Exception as exc:
            LOG.error("Failed to renew pullpoint: %s", exc)
            return False
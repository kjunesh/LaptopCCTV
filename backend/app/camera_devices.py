"""Camera discovery helpers.

DirectShow device indices are not stable across machines and USB ports.  The
enumeration package reports the names and indices that OpenCV uses, so the
dashboard can offer a pick-list instead of asking people to guess a number.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Optional

import cv2

LOG = logging.getLogger("laptopcctv.camera_devices")

_BACKENDS = {
    "dshow": getattr(cv2, "CAP_DSHOW", 700),
    "msmf": getattr(cv2, "CAP_MSMF", 1400),
    "any": cv2.CAP_ANY,
}


@dataclass(frozen=True)
class CameraDevice:
    index: int
    name: str
    source: str
    backend: str = "dshow"
    path: str = ""
    vid: Optional[int] = None
    pid: Optional[int] = None
    kind: str = "usb"

    def as_dict(self) -> dict:
        return {
            "index": self.index,
            "name": self.name,
            "source": self.source,
            "backend": self.backend,
            "path": self.path,
            "vid": self.vid,
            "pid": self.pid,
            "kind": self.kind,
        }


def _kind_for(name: str, path: str) -> str:
    lowered = f"{name} {path}".lower()
    if any(word in lowered for word in ("virtual", "transcreen", "transtream", "obs ", "manycam", "xsplit")):
        return "virtual"
    if any(word in lowered for word in ("integrated", "built-in", "built in", "internal")):
        return "built-in"
    return "usb"


def _api_preference(backend: str) -> int:
    if os.name != "nt":
        return cv2.CAP_ANY
    return _BACKENDS.get(backend, _BACKENDS["dshow"])


def _backend_label(backend: str) -> str:
    if os.name != "nt":
        return "any"
    return backend if backend in {"dshow", "msmf"} else "dshow"


def enumerate_camera_devices(backend: str = "dshow") -> tuple[list[CameraDevice], str]:
    """Return connected camera names and OpenCV indices.

    ``backend`` should be ``dshow`` (the default capture path on Windows) or
    ``msmf``.  The second return value is an error message when enumeration is
    unavailable; an empty list is still usable for manual configuration.
    """

    label = _backend_label(backend)
    api = _api_preference(label)
    try:
        from cv2_enumerate_cameras import enumerate_cameras
    except Exception as exc:  # pragma: no cover - optional dependency
        LOG.warning("Camera enumeration package unavailable: %s", exc)
        return [], "Camera name detection is unavailable in this build. Enter the source index manually."

    try:
        found = list(enumerate_cameras(api))
    except Exception as exc:
        LOG.warning("Camera enumeration failed: %s", exc)
        return [], f"Could not enumerate cameras: {exc}"

    devices: list[CameraDevice] = []
    seen: set[int] = set()
    for item in found:
        index = int(getattr(item, "index", -1))
        if index < 0 or index in seen:
            continue
        seen.add(index)
        name = str(getattr(item, "name", "") or f"Camera {index}").strip()
        path = str(getattr(item, "path", "") or "")
        devices.append(
            CameraDevice(
                index=index,
                name=name,
                source=str(index),
                backend=label,
                path=path,
                vid=getattr(item, "vid", None),
                pid=getattr(item, "pid", None),
                kind=_kind_for(name, path),
            )
        )
    devices.sort(key=lambda device: device.index)
    return devices, ""


def available_camera_indices(backend: str = "dshow") -> list[int]:
    """Indices worth trying for automatic fallback."""

    devices, error = enumerate_camera_devices(backend)
    if devices:
        return [device.index for device in devices]
    if error:
        # Enumeration failed (for example the optional package is missing).
        # A bounded probe still rescues laptops whose configured index changed.
        return _probe_camera_indices(backend)
    return []


def _probe_camera_indices(backend: str = "dshow", limit: int = 6) -> list[int]:
    api = _api_preference(_backend_label(backend))
    working: list[int] = []
    for index in range(limit):
        capture = None
        try:
            capture = cv2.VideoCapture(index, api)
            if not capture.isOpened():
                continue
            ok, frame = capture.read()
            if ok and frame is not None:
                working.append(index)
        except Exception:
            continue
        finally:
            if capture is not None:
                try:
                    capture.release()
                except Exception:
                    pass
    return working

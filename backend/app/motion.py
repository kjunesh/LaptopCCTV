"""Frame-difference motion detection with adjustable sensitivity."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Optional

import cv2
import numpy as np

from .settings_store import MotionSettings

LOG = logging.getLogger("laptopcctv.motion")


@dataclass
class MotionResult:
    active: bool = False
    triggered: bool = False
    area_percent: float = 0.0
    threshold_percent: float = 0.0


class MotionDetector:
    """Cheap grayscale motion detector designed for an old laptop CPU."""

    def __init__(self, settings: MotionSettings) -> None:
        self._settings = settings
        self._background: Optional[np.ndarray] = None
        self._started = time.monotonic()
        self._consecutive = 0
        self._active = False
        self._area = 0.0
        self._last_motion = 0.0

    def reconfigure(self, settings: MotionSettings) -> None:
        old_enabled = self._settings.enabled
        self._settings = settings
        if old_enabled != settings.enabled or not settings.enabled:
            self.reset()

    def reset(self) -> None:
        self._background = None
        self._started = time.monotonic()
        self._consecutive = 0
        self._active = False
        self._area = 0.0

    def update(self, frame: np.ndarray, now: Optional[float] = None) -> MotionResult:
        now = now if now is not None else time.monotonic()
        settings = self._settings
        if not settings.enabled:
            self._active = False
            self._area = 0.0
            return MotionResult(threshold_percent=settings.min_area_percent)
        if frame is None or frame.size == 0 or frame.shape[0] < 8 or frame.shape[1] < 8:
            return MotionResult()

        height, width = frame.shape[:2]
        target_width = 160
        target_height = max(1, int(height * target_width / width))
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        small = cv2.resize(gray, (target_width, target_height), interpolation=cv2.INTER_AREA)
        small = cv2.GaussianBlur(small, (5, 5), 0)

        if self._background is None or self._background.shape != small.shape:
            self._background = small.astype(np.float32)
            self._started = now
            self._consecutive = 0
            return MotionResult()

        warming_up = (now - self._started) < 2.5
        diff = cv2.absdiff(small, cv2.convertScaleAbs(self._background))
        _, mask = cv2.threshold(diff, settings.pixel_threshold, 255, cv2.THRESH_BINARY)
        mask = cv2.dilate(mask, np.ones((3, 3), np.uint8), iterations=1)
        area_percent = float(cv2.countNonZero(mask)) / float(mask.size) * 100.0
        moving = not warming_up and area_percent >= settings.min_area_percent

        if moving:
            self._consecutive += 1
        else:
            self._consecutive = 0
        triggered = moving and self._consecutive >= settings.consecutive_frames
        if triggered:
            self._last_motion = now
        self._active = triggered or (now - self._last_motion) < 2.0
        self._area = area_percent

        alpha = 0.12 if (warming_up or not moving) else 0.01
        cv2.accumulateWeighted(small.astype(np.float32), self._background, alpha)
        return MotionResult(
            active=self._active,
            triggered=triggered,
            area_percent=round(area_percent, 3),
            threshold_percent=settings.min_area_percent,
        )

    @property
    def status(self) -> dict:
        return {
            "enabled": self._settings.enabled,
            "active": bool(self._active),
            "area_percent": round(self._area, 3),
            "threshold_percent": self._settings.min_area_percent,
            "sensitivity": self._settings.sensitivity,
        }

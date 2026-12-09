"""Adaptive low-light enhancement for camera frames.

The camera sensor still has to receive some light.  This module lifts the
signal that is there, suppresses colour noise and can render a monochrome or
green "night vision" look.  A frame with no usable signal is deliberately left
dark instead of being turned into amplified sensor noise.
"""

from __future__ import annotations

from typing import Optional

import cv2
import numpy as np

_MODES = {"auto", "mono", "green"}
_MIN_USABLE_LUMA = 3.0
_FULL_SIGNAL_LUMA = 10.0
_TOO_DARK_LUMA = 5.0


def _smoothstep(edge0: float, edge1: float, value: float) -> float:
    """Return a smooth 0..1 ramp between two edges."""

    if edge0 == edge1:
        return 1.0 if value >= edge1 else 0.0
    x = min(1.0, max(0.0, (value - edge0) / (edge1 - edge0)))
    return x * x * (3.0 - 2.0 * x)


class NightVisionProcessor:
    """Stateful, low-cost low-light enhancer.

    The processor keeps a small amount of temporal state so that the mode can
    fade in and out instead of flickering, and so that static sensor noise is
    averaged over consecutive frames.
    """

    def __init__(self) -> None:
        self._level = 0.0
        self._luma = 0.0
        self._too_dark = False
        self._previous_y: Optional[np.ndarray] = None
        self._previous_shape: Optional[tuple[int, int]] = None
        self._clahe: Optional[cv2.CLAHE] = None
        self._clahe_key = -1.0
        self._gamma_lut: Optional[np.ndarray] = None
        self._gamma_key = -1.0

    def reset(self) -> None:
        """Drop temporal state after a reopen or a format change."""

        self._level = 0.0
        self._previous_y = None
        self._previous_shape = None

    def status(
        self,
        *,
        enabled: bool,
        mode: str,
        threshold: int,
    ) -> dict:
        """Return a JSON-friendly snapshot for the camera status API."""

        return {
            "enabled": bool(enabled),
            "mode": mode if mode in _MODES else "auto",
            "threshold": int(threshold),
            "active": bool(enabled and self._level >= 0.15),
            "level": round(self._level, 2),
            "scene_luma": round(self._luma, 1),
            "too_dark": bool(enabled and self._too_dark),
        }

    def process(
        self,
        frame: np.ndarray,
        *,
        enabled: bool,
        mode: str = "auto",
        strength: int = 70,
        threshold: int = 50,
    ) -> np.ndarray:
        """Return an enhanced copy of *frame*, or the original when inactive."""

        strength = max(0, min(100, int(strength)))
        if not enabled or strength <= 0:
            self.reset()
            self._too_dark = False
            return frame
        if frame.ndim != 3 or frame.shape[2] < 3 or frame.shape[0] < 8 or frame.shape[1] < 8:
            return frame

        height, width = frame.shape[:2]
        if self._previous_shape not in (None, (height, width)):
            self.reset()

        # A small grayscale copy is enough to judge scene brightness and is
        # much cheaper than measuring the full-resolution frame.
        sample = cv2.resize(frame, (160, 90), interpolation=cv2.INTER_AREA)
        self._luma = float(cv2.cvtColor(sample, cv2.COLOR_BGR2GRAY).mean())
        self._too_dark = self._luma < _TOO_DARK_LUMA

        usable = _smoothstep(_MIN_USABLE_LUMA, _FULL_SIGNAL_LUMA, self._luma)
        target = 0.0
        if threshold > 0 and self._luma < threshold:
            if self._luma <= threshold * 0.55:
                target = 1.0
            else:
                target = (threshold - self._luma) / max(1.0, threshold * 0.45)
        target *= usable

        # Engage quickly when it gets dark, release slowly to avoid pumping.
        rate = 0.35 if target > self._level else 0.08
        self._level += (target - self._level) * rate
        if self._level < 0.01:
            self._level = 0.0
            self._previous_y = None
            self._previous_shape = (height, width)
            return frame
        self._previous_shape = (height, width)

        effective = self._level * (0.4 + 0.6 * strength / 100.0)
        mode = mode if mode in _MODES else "auto"

        ycrcb = cv2.cvtColor(frame, cv2.COLOR_BGR2YCrCb)
        y, cr, cb = cv2.split(ycrcb)

        # Temporal averaging is cheap and removes a lot of static sensor
        # grain.  Keep it modest so moving objects do not smear badly.
        if self._previous_y is not None and self._previous_y.shape == y.shape:
            blend = 0.35 * self._level
            y = cv2.addWeighted(y, 1.0 - blend, self._previous_y, blend, 0)
        self._previous_y = y.copy()

        gamma = 1.0 - 0.60 * effective
        if gamma < 0.999:
            key = round(gamma, 3)
            if self._gamma_lut is None or key != self._gamma_key:
                values = np.arange(256, dtype=np.float32) / 255.0
                self._gamma_lut = np.clip(
                    np.power(values, gamma) * 255.0, 0, 255
                ).astype(np.uint8)
                self._gamma_key = key
            y = cv2.LUT(y, self._gamma_lut)

        clip = 1.5 + 3.0 * effective
        key = round(clip, 2)
        if self._clahe is None or key != self._clahe_key:
            self._clahe = cv2.createCLAHE(clipLimit=clip, tileGridSize=(8, 8))
            self._clahe_key = key
        y = self._clahe.apply(y)

        # A gentle unsharp pass restores edges that denoising softens.
        if effective > 0.2:
            blurred = cv2.GaussianBlur(y, (0, 0), 1.0)
            amount = 0.20 * effective
            y = cv2.addWeighted(y, 1.0 + amount, blurred, -amount, 0)

        if mode == "mono":
            output = cv2.cvtColor(y, cv2.COLOR_GRAY2BGR)
        elif mode == "green":
            dark = (y.astype(np.uint16) // 10).astype(np.uint8)
            output = cv2.merge([dark, y, dark])
        else:
            # Colour information is unreliable at low light.  Blur and
            # desaturate chroma rather than amplifying rainbow speckles.
            cr = cv2.GaussianBlur(cr, (5, 5), 0)
            cb = cv2.GaussianBlur(cb, (5, 5), 0)
            cr = cv2.addWeighted(cr, 0.72, np.full_like(cr, 128), 0.28, 0)
            cb = cv2.addWeighted(cb, 0.72, np.full_like(cb, 128), 0.28, 0)
            output = cv2.cvtColor(cv2.merge([y, cr, cb]), cv2.COLOR_YCrCb2BGR)

        return cv2.addWeighted(output, self._level, frame, 1.0 - self._level, 0)

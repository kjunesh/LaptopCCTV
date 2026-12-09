"""Tests for the adaptive low-light / night-vision frame processor."""

from __future__ import annotations

import numpy as np

from app.night_vision import NightVisionProcessor


def _frame(value: int, width: int = 160, height: int = 120) -> np.ndarray:
    return np.full((height, width, 3), value, dtype=np.uint8)


def _warm(processor: NightVisionProcessor, frame: np.ndarray, frames: int = 12, **kwargs) -> np.ndarray:
    output = frame
    for _ in range(frames):
        output = processor.process(frame, **kwargs)
    return output


def test_disabled_returns_frame_untouched() -> None:
    processor = NightVisionProcessor()
    frame = _frame(8)
    output = processor.process(
        frame,
        enabled=False,
        mode="auto",
        strength=80,
        threshold=60,
    )
    assert np.array_equal(output, frame)
    status = processor.status(enabled=False, mode="auto", threshold=60)
    assert status["active"] is False
    assert status["level"] == 0.0


def test_pitch_black_frame_is_not_amplified() -> None:
    processor = NightVisionProcessor()
    frame = np.zeros((120, 160, 3), dtype=np.uint8)
    output = _warm(
        processor,
        frame,
        frames=8,
        enabled=True,
        mode="auto",
        strength=100,
        threshold=80,
    )
    assert np.array_equal(output, frame)
    status = processor.status(enabled=True, mode="auto", threshold=80)
    assert status["too_dark"] is True
    assert status["active"] is False


def test_dim_frame_is_brightened() -> None:
    processor = NightVisionProcessor()
    frame = _frame(8)
    output = _warm(
        processor,
        frame,
        frames=12,
        enabled=True,
        mode="auto",
        strength=80,
        threshold=60,
    )
    assert float(output.mean()) > float(frame.mean()) + 10.0
    status = processor.status(enabled=True, mode="auto", threshold=60)
    assert status["active"] is True
    assert status["too_dark"] is False
    assert status["level"] > 0.5


def test_mono_mode_removes_colour() -> None:
    processor = NightVisionProcessor()
    frame = _frame(24)
    output = _warm(
        processor,
        frame,
        frames=12,
        enabled=True,
        mode="mono",
        strength=80,
        threshold=60,
    )
    assert np.array_equal(output[:, :, 0], output[:, :, 1])
    assert np.array_equal(output[:, :, 1], output[:, :, 2])


def test_green_mode_keeps_green_channel() -> None:
    processor = NightVisionProcessor()
    frame = _frame(24)
    output = _warm(
        processor,
        frame,
        frames=12,
        enabled=True,
        mode="green",
        strength=80,
        threshold=60,
    )
    green = output[:, :, 1].astype(np.int16)
    red = output[:, :, 2].astype(np.int16)
    blue = output[:, :, 0].astype(np.int16)
    assert float(green.mean()) > float(red.mean())
    assert float(green.mean()) > float(blue.mean())


def test_bright_scene_stays_inactive() -> None:
    processor = NightVisionProcessor()
    frame = _frame(180)
    output = _warm(
        processor,
        frame,
        frames=6,
        enabled=True,
        mode="auto",
        strength=100,
        threshold=60,
    )
    assert np.array_equal(output, frame)
    status = processor.status(enabled=True, mode="auto", threshold=60)
    assert status["active"] is False
    assert status["scene_luma"] > 150

"""Tests for the microphone cleanup chain (low-cut, anti-alias, noise gate)."""

from __future__ import annotations

import numpy as np
import pytest
from pydantic import ValidationError

from app.audio import LIVE_SAMPLE_RATE, AudioManager
from app.settings_store import AudioSettings


def _manager(**kwargs) -> AudioManager:
    return AudioManager(AudioSettings(enabled=True, **kwargs))


def _tone(freq: float, rate: int = 48000, seconds: float = 0.5, amp: float = 8000) -> np.ndarray:
    t = np.arange(int(rate * seconds)) / rate
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.int16)


def _rms(pcm: bytes) -> float:
    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    return float(np.sqrt(np.mean(samples ** 2))) if samples.size else 0.0


def test_resamples_to_live_rate_and_keeps_voice_tone() -> None:
    manager = _manager(noise_gate_enabled=False, high_pass_hz=150)
    out = manager._convert(_tone(1000, seconds=0.5).tobytes(), 48000, 0)
    samples = np.frombuffer(out, dtype=np.int16)
    assert abs(samples.size - int(LIVE_SAMPLE_RATE * 0.5)) <= 2
    crossings = float(np.mean(np.abs(np.diff(np.sign(samples))) > 0))
    estimate = crossings * LIVE_SAMPLE_RATE / 2
    assert 800 < estimate < 1200


def test_low_cut_removes_rumble_but_keeps_speech_band() -> None:
    rumble = _rms(_manager(noise_gate_enabled=False, high_pass_hz=150)._convert(_tone(60).tobytes(), 48000, 0))
    voice = _rms(_manager(noise_gate_enabled=False, high_pass_hz=150)._convert(_tone(1000).tobytes(), 48000, 0))
    assert rumble < voice * 0.25


def test_low_cut_can_be_disabled() -> None:
    raw = _rms(_manager(noise_gate_enabled=False, high_pass_hz=0)._convert(_tone(60).tobytes(), 48000, 0))
    filtered = _rms(_manager(noise_gate_enabled=False, high_pass_hz=150)._convert(_tone(60).tobytes(), 48000, 0))
    assert raw > filtered * 4


def test_anti_alias_rejects_frequencies_above_nyquist() -> None:
    manager = _manager(noise_gate_enabled=False, high_pass_hz=0)
    alias = _rms(manager._convert(_tone(10000).tobytes(), 48000, 0))
    reference = _rms(_manager(noise_gate_enabled=False, high_pass_hz=0)._convert(_tone(1000).tobytes(), 48000, 0))
    assert alias < reference * 0.2


def test_noise_gate_attenuates_hiss() -> None:
    quiet = _tone(400, seconds=1.0, amp=100).tobytes()
    gated = _rms(_manager(noise_gate_enabled=True, noise_gate_threshold_db=-30, high_pass_hz=0)._convert(quiet, 48000, 0))
    plain = _rms(_manager(noise_gate_enabled=False, high_pass_hz=0)._convert(quiet, 48000, 0))
    assert gated < plain * 0.6


def test_noise_gate_keeps_loud_sound() -> None:
    loud = _tone(400, seconds=1.0, amp=6000).tobytes()
    gated = _rms(_manager(noise_gate_enabled=True, noise_gate_threshold_db=-30, high_pass_hz=0)._convert(loud, 48000, 0))
    plain = _rms(_manager(noise_gate_enabled=False, high_pass_hz=0)._convert(loud, 48000, 0))
    assert gated > plain * 0.9


def test_gain_is_applied() -> None:
    base = _rms(_manager(noise_gate_enabled=False, high_pass_hz=0)._convert(_tone(1000).tobytes(), 48000, 0))
    boosted = _rms(_manager(noise_gate_enabled=False, high_pass_hz=0)._convert(_tone(1000).tobytes(), 48000, 6))
    assert boosted > base * 1.7


def test_16k_input_passes_through_unchanged_length() -> None:
    manager = _manager(noise_gate_enabled=False, high_pass_hz=0)
    pcm = _tone(1000, rate=LIVE_SAMPLE_RATE, seconds=0.25)
    out = manager._convert(pcm.tobytes(), LIVE_SAMPLE_RATE, 0)
    assert len(out) == len(pcm.tobytes())


def test_audio_cleanup_settings_validation() -> None:
    assert AudioSettings().high_pass_hz == 150
    assert AudioSettings().noise_gate_enabled is True
    assert AudioSettings().noise_gate_threshold_db == -40
    with pytest.raises(ValidationError):
        AudioSettings(high_pass_hz=501)
    with pytest.raises(ValidationError):
        AudioSettings(noise_gate_threshold_db=-90)

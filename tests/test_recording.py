"""Unit tests for the recorder frame pacing schedule."""

from __future__ import annotations

import queue

import numpy as np

from app.recording import Recorder


class _FakeSession:
    def __init__(self, fps: int) -> None:
        self.fps = fps
        self.next_enqueue = 0.0
        self.last_motion = 0.0
        self.frames = 0
        self.dropped = 0
        self.writer = object()


def _recorder(fps: int, max_queue: int = 0) -> tuple[Recorder, _FakeSession]:
    recorder = object.__new__(Recorder)
    recorder._current = _FakeSession(fps)  # type: ignore[attr-defined]
    recorder._write_queue = queue.Queue(maxsize=max_queue)  # type: ignore[attr-defined]
    return recorder, recorder._current  # type: ignore[attr-defined]


def _frame() -> np.ndarray:
    return np.zeros((4, 4, 3), dtype=np.uint8)


def test_exact_fps_source_enqueues_every_frame() -> None:
    recorder, session = _recorder(fps=12)

    for index in range(60):
        recorder._enqueue_frame(_frame(), index / 12.0)

    assert session.frames == 60
    assert session.dropped == 0
    assert recorder._write_queue.qsize() == 60  # type: ignore[attr-defined]


def test_faster_source_is_downsampled_to_target_fps() -> None:
    recorder, session = _recorder(fps=12)

    # A 15 fps camera feeding a 12 fps recorder for ten seconds.
    for index in range(151):
        recorder._enqueue_frame(_frame(), index / 15.0)

    assert 118 <= session.frames <= 122
    assert session.dropped == 0


def test_capture_stall_resyncs_instead_of_bursting() -> None:
    recorder, session = _recorder(fps=12)

    recorder._enqueue_frame(_frame(), 0.0)
    recorder._enqueue_frame(_frame(), 1 / 12.0)
    assert session.frames == 2

    # A five-second stall must not enqueue dozens of catch-up frames.
    recorder._enqueue_frame(_frame(), 5.0)
    assert session.frames == 3
    assert 5.0 < session.next_enqueue <= 5.0 + 1 / 12.0 + 1e-9


def test_queue_full_frame_is_not_counted() -> None:
    recorder, session = _recorder(fps=12, max_queue=1)
    recorder._write_queue.put(("existing", None, _frame()))  # type: ignore[attr-defined]

    recorder._enqueue_frame(_frame(), 0.0)

    assert session.frames == 0
    assert session.dropped == 1

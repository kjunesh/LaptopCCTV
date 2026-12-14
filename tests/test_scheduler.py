"""Tests for the recording-mode timer schedules and runtime mode override."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from app.recording import RecorderPool
from app.scheduler import ScheduleManager
from app.settings_store import ScheduleSettings, default_settings


class FakeRecorder:
    def __init__(self) -> None:
        self.modes: list[str] = []

    def set_mode(self, mode: str) -> None:
        self.modes.append(mode)


def _manager(recorder: FakeRecorder) -> ScheduleManager:
    multi_cam = SimpleNamespace(list_cameras=lambda: [], get_camera=lambda _cam_id: None)
    return ScheduleManager(multi_cam, recorder)  # type: ignore[arg-type]


def _schedule(config: dict, cron: str = "30 18 * * *") -> ScheduleSettings:
    return ScheduleSettings(
        id="timer_test",
        name="Timer test",
        type="recording_mode",
        cron_expression=cron,
        config=config,
        timezone="UTC",
        enabled=True,
    )


def test_recording_mode_schedule_sets_recorder_mode() -> None:
    recorder = FakeRecorder()
    manager = _manager(recorder)
    manager._recording_mode_schedule(_schedule({"mode": "continuous"}))
    assert recorder.modes == ["continuous"]

    manager._recording_mode_schedule(_schedule({"mode": "motion"}))
    manager._recording_mode_schedule(_schedule({"mode": "bogus"}))
    assert recorder.modes == ["continuous", "motion"]


def test_schedule_manager_registers_recording_mode() -> None:
    recorder = FakeRecorder()
    manager = _manager(recorder)
    manager.start()
    try:
        assert manager.add_schedule(_schedule({"mode": "continuous"})) is True
        assert any(job.id == "timer_test" for job in manager.get_schedules())
    finally:
        manager.stop()


def test_recorder_pool_mode_override_survives_settings_reload(tmp_path: Path) -> None:
    paths = SimpleNamespace(
        data_dir=tmp_path,
        recordings_dir=tmp_path / "recordings",
        temp_dir=tmp_path / "temp",
    )
    paths.recordings_dir.mkdir(exist_ok=True)
    paths.temp_dir.mkdir(exist_ok=True)
    pool = RecorderPool(
        SimpleNamespace(),  # type: ignore[arg-type]
        paths,  # type: ignore[arg-type]
        default_settings(),
        SimpleNamespace(),  # type: ignore[arg-type]
    )
    recorder = pool.for_camera("primary")
    assert recorder.status()["mode"] == "motion"

    pool.set_mode("continuous")
    assert recorder.status()["mode"] == "continuous"

    pool.configure(default_settings())
    assert recorder.status()["mode"] == "continuous"


def test_recording_timer_schedule_api(admin) -> None:
    client, csrf, _user = admin
    headers = {"x-csrf-token": csrf}
    payload = {
        "id": "recording_timer_start",
        "name": "Continuous recording - start",
        "type": "recording_mode",
        "camera_ids": [],
        "cron_expression": "30 18 * * *",
        "config": {"mode": "continuous"},
        "timezone": "UTC",
        "enabled": True,
    }
    response = client.post("/api/v3/schedules", json=payload, headers=headers)
    assert response.status_code == 200, response.text

    store = client.app.state.services.settings
    saved = store.get().schedules["recording_timer_start"]
    assert saved.type == "recording_mode"
    assert saved.config["mode"] == "continuous"

    update = client.patch(
        "/api/v3/schedules/recording_timer_start",
        json={"cron_expression": "0 6 * * *"},
        headers=headers,
    )
    assert update.status_code == 200, update.text
    assert store.get().schedules["recording_timer_start"].cron_expression == "0 6 * * *"

"""Tests for the four-camera configuration and per-camera recording pool."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.database import Database
from app.models import Setting
from app.recording import RecorderPool
from app.settings_store import (
    CameraV3Settings,
    MAX_CAMERAS,
    RuntimeSettings,
    SettingsStore,
    default_settings,
)
from app.utils import utcnow

import json


def _camera(cam_id: str, index: int, enabled: bool = True) -> CameraV3Settings:
    return CameraV3Settings(
        id=cam_id,
        name=f"Camera {index + 1}",
        type="virtual",
        source=f"http://localhost/{cam_id}",
        enabled=enabled,
        width=320,
        height=240,
        fps=5,
        stream_fps=5,
    )


def test_defaults_have_four_disabled_extra_slots() -> None:
    cameras = default_settings().cameras
    assert set(cameras) == {"primary", "secondary", "camera3", "camera4"}
    assert cameras["primary"].enabled is True
    assert cameras["secondary"].enabled is False
    assert cameras["camera3"].enabled is False
    assert cameras["camera4"].enabled is False


def test_at_most_four_cameras() -> None:
    cameras = {f"cam{index}": _camera(f"cam{index}", index) for index in range(MAX_CAMERAS)}
    settings = RuntimeSettings(cameras=cameras)
    assert len(settings.cameras) == MAX_CAMERAS

    cameras["cam5"] = _camera("cam5", 4)
    with pytest.raises(ValidationError, match="At most 4 cameras"):
        RuntimeSettings(cameras=cameras)


def test_existing_store_gets_extra_camera_slots(database: Database) -> None:
    stored = {
        "cameras": {
            "primary": _camera("primary", 0).model_dump(),
            "secondary": _camera("secondary", 1, enabled=False).model_dump(),
        }
    }
    with database.session() as session:
        session.add(Setting(key="runtime", value=json.dumps(stored), updated_at=utcnow()))

    cameras = SettingsStore(database).get().cameras
    assert set(cameras) == {"primary", "secondary", "camera3", "camera4"}
    assert cameras["camera3"].enabled is False
    assert cameras["camera4"].enabled is False


def test_recorder_pool_creates_one_recorder_per_camera(monkeypatch) -> None:
    created: dict[str, object] = {}

    class FakeRecorder:
        def __init__(self, *args, **kwargs) -> None:
            self.configure_calls = 0
            self.started = False

        def configure(self, _settings) -> None:
            self.configure_calls += 1

        def start(self) -> None:
            self.started = True

        def stop(self) -> None:
            self.started = False

        def status(self) -> dict:
            return {"mode": "motion", "active": False, "processing": False}

    def fake_recorder(*args, **kwargs):
        recorder = FakeRecorder()
        created[str(len(created))] = recorder
        return recorder

    monkeypatch.setattr("app.recording.Recorder", fake_recorder)
    pool = RecorderPool(
        SimpleNamespace(),  # type: ignore[arg-type]
        SimpleNamespace(temp_dir=SimpleNamespace(mkdir=lambda **_: None)),  # type: ignore[arg-type]
        default_settings(),
        SimpleNamespace(),  # type: ignore[arg-type]
    )

    first = pool.for_camera("primary")
    second = pool.for_camera("camera3")
    assert first is not second
    assert pool.for_camera("primary") is first

    pool.configure(default_settings())
    assert first.configure_calls == 1
    assert second.configure_calls == 1
    pool.start()
    assert first.started and second.started
    pool.stop()
    assert not first.started and not second.started

    status = pool.status()
    assert set(status["cameras"]) == {"primary", "camera3"}
    assert status["active_cameras"] == []


def test_four_cameras_are_announced_by_status_and_websocket(admin) -> None:
    client, _csrf, _user = admin
    settings_store = client.app.state.services.settings
    cameras = {f"cam{index}": _camera(f"cam{index}", index) for index in range(4)}
    settings_store.update({"cameras": cameras}, replace={"cameras"})

    status_payload = client.get("/api/status").json()
    status_ids = [camera["camera_id"] for camera in status_payload.get("cameras", [])]
    assert status_ids == list(cameras)
    assert [camera["name"] for camera in status_payload["cameras"]] == [
        camera.name for camera in cameras.values()
    ]

    with client.websocket_connect("/ws/live?profile=lo&audio=false") as websocket:
        hello = websocket.receive_json()
        assert hello["type"] == "hello"
        announced = hello.get("cameras", [])
        assert [camera["camera_id"] for camera in announced] == list(cameras)
        assert [camera["camera_index"] for camera in announced] == [0, 1, 2, 3]

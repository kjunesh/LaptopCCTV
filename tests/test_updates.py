"""Tests for internet/update checks and camera discovery."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from app import __version__
from app.camera import CameraManager
from app.camera_devices import CameraDevice
from app.settings_store import CameraSettings, MotionSettings
from app.updates import UpdateService, normalize_manifest, update_available, version_key


def test_version_comparison() -> None:
    assert version_key("v1.2.3") == (1, 2, 3)
    assert version_key("2.0") == (2, 0, 0)
    assert update_available("1.2.0", "1.1.9")
    assert not update_available("1.1.0", "1.1.0")
    assert not update_available("", "1.1.0")


def test_normalize_github_release() -> None:
    manifest = normalize_manifest(
        {
            "tag_name": "v1.4.0",
            "body": "Faster startup",
            "assets": [
                {"name": "notes.txt", "browser_download_url": "https://example.com/notes.txt"},
                {"name": "Lycandrone-Server-Setup.exe", "browser_download_url": "https://example.com/setup.exe"},
            ],
        }
    )
    assert manifest["latest_version"] == "v1.4.0"
    assert manifest["download_url"] == "https://example.com/setup.exe"
    assert manifest["notes"] == "Faster startup"


def test_normalize_github_release_prefers_asset_over_api_url() -> None:
    manifest = normalize_manifest(
        {
            "tag_name": "v3.0.0",
            "url": "https://api.github.com/repos/kjunesh/LaptopCCTV/releases/1",
            "html_url": "https://github.com/kjunesh/LaptopCCTV/releases/tag/v3.0.0",
            "assets": [
                {
                    "name": "Lycandrone-Server-Setup-3.0.0.exe",
                    "browser_download_url": "https://github.com/kjunesh/LaptopCCTV/releases/download/v3.0.0/setup.exe",
                }
            ],
        }
    )
    assert manifest["latest_version"] == "v3.0.0"
    assert manifest["download_url"].endswith("/releases/download/v3.0.0/setup.exe")


def test_normalize_rejects_unsafe_download() -> None:
    manifest = normalize_manifest({"version": "9.9.9", "download_url": "javascript:alert(1)"})
    assert manifest["download_url"] == ""


def test_update_service_reads_manifest(monkeypatch) -> None:
    fake_settings = SimpleNamespace(
        system=SimpleNamespace(
            update_manifest_url="https://example.com/release.json",
            update_check_enabled=True,
        )
    )

    class FakeResponse:
        status_code = 200

        def __init__(self, payload=None, text="ok") -> None:
            self._payload = payload
            self.text = text

        def raise_for_status(self) -> None:
            return None

        def json(self):
            return self._payload

    def fake_get(url, **_kwargs):
        if "release.json" in url:
            return FakeResponse(
                {"version": "9.9.9", "download_url": "https://example.com/setup.exe", "notes": "New"}
            )
        return FakeResponse(text="trace")

    monkeypatch.setattr("app.updates.httpx.get", fake_get)
    service = UpdateService(SimpleNamespace(get=lambda: fake_settings))  # type: ignore[arg-type]
    result = service.check(force=True)
    assert result["internet"]["online"] is True
    assert result["latest_version"] == "9.9.9"
    assert result["update_available"] is True
    assert result["download_url"] == "https://example.com/setup.exe"
    assert result["current_version"] == __version__


def test_update_service_without_manifest_skips_network(monkeypatch) -> None:
    fake_settings = SimpleNamespace(
        system=SimpleNamespace(update_manifest_url="", update_check_enabled=True)
    )
    calls: list[str] = []

    def fake_get(url, **_kwargs):
        calls.append(url)

        class FakeResponse:
            status_code = 200
            text = "ok"

        return FakeResponse()

    monkeypatch.setattr("app.updates.httpx.get", fake_get)
    service = UpdateService(SimpleNamespace(get=lambda: fake_settings))  # type: ignore[arg-type]
    result = service.check(force=True)
    assert result["configured"] is False
    assert result["error"]
    assert len(calls) == 1  # only the internet reachability probe


def test_camera_falls_back_to_detected_device(monkeypatch) -> None:
    manager = CameraManager(CameraSettings(source="9"), MotionSettings())
    calls: list[str | int] = []

    class FakeCapture:
        def get(self, _prop):
            return 640

    def fake_open(source, _settings, *, backend_only=False):
        calls.append(source)
        if source == 9:
            raise RuntimeError("missing")
        return FakeCapture(), 700, np.zeros((480, 640, 3), dtype=np.uint8)

    monkeypatch.setattr(manager, "_open_device", fake_open)
    monkeypatch.setattr("app.camera_devices.available_camera_indices", lambda _backend: [0, 2])
    try:
        assert manager._open_capture(manager.settings) is True
        status = manager.status()
        assert calls == [9, 0]
        assert status["source_active"] == "0"
        assert status["fallback_active"] is True
    finally:
        manager._close_capture()


def test_camera_fallback_can_be_disabled(monkeypatch) -> None:
    manager = CameraManager(
        CameraSettings(source="9", auto_fallback=False), MotionSettings()
    )

    def fake_open(source, _settings, *, backend_only=False):
        raise RuntimeError("missing")

    monkeypatch.setattr(manager, "_open_device", fake_open)
    assert manager._open_capture(manager.settings) is False
    assert manager.status()["fallback_active"] is False


def test_camera_devices_endpoint(admin, monkeypatch) -> None:
    client, _csrf, _user = admin
    device = CameraDevice(index=0, name="USB Camera", source="0", backend="dshow", kind="usb")
    monkeypatch.setattr(
        "app.routers.settings.enumerate_camera_devices",
        lambda backend: ([device], ""),
    )
    response = client.get("/api/camera/devices")
    assert response.status_code == 200
    payload = response.json()
    assert payload["devices"][0]["name"] == "USB Camera"
    assert payload["configured"]["primary"] == "simulator"

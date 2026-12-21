"""Tests for validated runtime settings, masking and persistence."""

from __future__ import annotations

import json
import smtplib

import pytest
from pydantic import ValidationError

from app.alerts import AlertService, _smtp_error_detail, _smtp_is_transient
from app.database import Database
from app.models import Setting
from app.settings_store import (
    MASK,
    AlertSettings,
    CameraSettings,
    CameraV3Settings,
    DdnsSettings,
    MotionSettings,
    RecordingSettings,
    RuntimeSettings,
    SecuritySettings,
    SettingsStore,
    default_settings,
)
from app.utils import utcnow


def test_defaults() -> None:
    settings = RuntimeSettings()
    assert settings.camera.source == "0"
    assert settings.camera.width == 1280
    assert settings.camera.height == 720
    assert settings.camera.stream_fps == 10
    assert settings.recording.mode == "motion"
    assert settings.recording.segment_minutes == 10
    assert settings.recording.retention_days == 14
    assert settings.motion.enabled is True
    assert settings.audio.enabled is False
    assert settings.security.login_max_attempts == 5
    assert settings.alerts.cooldown_seconds == 300
    assert settings.ddns.provider == "duckdns"
    assert settings.system.public_ip_enabled is True
    assert settings.secondary_camera.enabled is False
    assert settings.secondary_camera.name == "Laptop Webcam"
    assert settings.secondary_camera.source == "1"
    assert settings.secondary_camera.width == 1280
    assert settings.secondary_camera.height == 720
    assert settings.secondary_camera.fps == 10


def test_camera_brightness_default_and_validation() -> None:
    assert CameraSettings().brightness == 100
    assert CameraSettings(brightness=150).brightness == 150
    with pytest.raises(ValidationError):
        CameraSettings(brightness=49)
    with pytest.raises(ValidationError):
        CameraSettings(brightness=201)


def test_secondary_camera_distinct_source() -> None:
    enabled = RuntimeSettings(
        secondary_camera={"enabled": True, "source": "1"},
    )
    assert enabled.secondary_camera.enabled is True
    assert enabled.secondary_camera.source == "1"

    disabled_same_source = RuntimeSettings(secondary_camera={"enabled": False, "source": "0"})
    assert disabled_same_source.secondary_camera.enabled is False

    with pytest.raises(ValidationError):
        RuntimeSettings(secondary_camera={"enabled": True, "source": "0"})


def test_camera_normalization_and_limits() -> None:
    camera = CameraSettings(
        source=" 1 ",
        width=1281,
        height=721,
        fps=12,
        stream_fps=30,
        low_stream_width=1280,
        low_stream_fps=15,
        fourcc="mjpg",
    )
    assert camera.source == "1"
    assert camera.width == 1280
    assert camera.height == 720
    assert camera.stream_fps == 12  # capped at capture fps
    assert camera.low_stream_width == 1280
    assert camera.low_stream_fps == 12  # capped at stream fps
    assert camera.fourcc == "MJPG"

    capped = CameraSettings(
        width=640, height=480, fps=30, stream_fps=30, low_stream_width=1280, low_stream_fps=15
    )
    assert capped.low_stream_width == 640  # capped at width
    assert capped.low_stream_fps == 15

    simulator = CameraSettings(source="simulator")
    assert simulator.source == "simulator"

    with pytest.raises(ValidationError):
        CameraSettings(source="not-a-source")
    with pytest.raises(ValidationError):
        CameraSettings(fourcc="ABC")


def test_motion_threshold() -> None:
    low = MotionSettings(sensitivity=1)
    mid = MotionSettings(sensitivity=50)
    high = MotionSettings(sensitivity=100)
    assert low.pixel_threshold > mid.pixel_threshold > high.pixel_threshold
    assert 5 <= high.pixel_threshold <= 80


def test_recording_directory_is_relative() -> None:
    assert RecordingSettings(directory="archive\\recordings").directory == "archive/recordings"
    assert RecordingSettings(directory="/recordings/").directory == "recordings"
    assert RecordingSettings(directory="").directory == ""
    with pytest.raises(ValidationError):
        RecordingSettings(directory="../outside")
    with pytest.raises(ValidationError):
        RecordingSettings(directory="a/../b")


def test_security_whitelist_validation() -> None:
    security = SecuritySettings(ip_whitelist=["192.168.1.0/24", " 10.0.0.5 ", "192.168.1.0/24"])
    assert security.ip_whitelist == ["192.168.1.0/24", "10.0.0.5"]
    with pytest.raises(ValidationError):
        SecuritySettings(ip_whitelist=["not-an-ip"])


def test_alert_requirements() -> None:
    assert AlertSettings().telegram_enabled is False
    assert AlertSettings().smtp_provider == "custom"
    with pytest.raises(ValidationError):
        AlertSettings(smtp_provider="unknown")
    with pytest.raises(ValidationError):
        AlertSettings(telegram_enabled=True)
    with pytest.raises(ValidationError):
        AlertSettings(email_enabled=True, smtp_host="smtp.example.com")
    with pytest.raises(ValidationError):
        AlertSettings(smtp_to="not-an-email")
    with pytest.raises(ValidationError):
        AlertSettings(whatsapp_enabled=True)
    with pytest.raises(ValidationError):
        AlertSettings(whatsapp_webhook_url="ftp://hooks.example.com/whatsapp")
    whatsapp = AlertSettings(
        whatsapp_enabled=True,
        whatsapp_webhook_url="https://hooks.example.com/whatsapp",
    )
    assert whatsapp.whatsapp_webhook_url == "https://hooks.example.com/whatsapp"
    valid = AlertSettings(
        email_enabled=True,
        smtp_host="smtp.example.com",
        smtp_from="camera@example.com",
        smtp_to="a@example.com, b@example.com",
    )
    assert valid.smtp_to == "a@example.com, b@example.com"


def test_email_requires_password_when_user_set() -> None:
    alerts = AlertSettings(
        email_enabled=True,
        smtp_host="smtp.gmail.com",
        smtp_user="camera@gmail.com",
        smtp_from="camera@gmail.com",
        smtp_to="you@gmail.com",
    )
    ok, detail = AlertService._send_email(None, alerts, "test", None)  # type: ignore[arg-type]
    assert ok is False
    assert "password is missing" in detail.lower()


def test_smtp_error_hints() -> None:
    gmail = AlertSettings(smtp_provider="gmail", smtp_host="smtp.gmail.com")
    detail = _smtp_error_detail(smtplib.SMTPAuthenticationError(535, b"Bad credentials"), gmail)
    assert "app password" in detail.lower()

    outlook = AlertSettings(smtp_provider="outlook", smtp_host="smtp.office365.com")
    detail = _smtp_error_detail(smtplib.SMTPAuthenticationError(535, b"Bad credentials"), outlook)
    assert "oauth2" in detail.lower()

    detail = _smtp_error_detail(smtplib.SMTPServerDisconnected("Connection unexpectedly closed"), gmail)
    assert "16-character" in detail

    assert _smtp_is_transient(smtplib.SMTPResponseException(451, b"temporary"))
    assert _smtp_is_transient(smtplib.SMTPConnectError(421, b"refused"))
    assert not _smtp_is_transient(smtplib.SMTPAuthenticationError(535, b"bad"))


def test_ddns_requirements() -> None:
    with pytest.raises(ValidationError):
        DdnsSettings(enabled=True, provider="duckdns")
    with pytest.raises(ValidationError):
        DdnsSettings(enabled=True, provider="noip", domain="home.example.net")
    with pytest.raises(ValidationError):
        DdnsSettings(enabled=True, provider="custom", custom_url="https://dns.example.net/update")
    valid = DdnsSettings(
        enabled=True,
        provider="custom",
        custom_url="https://dns.example.net/update?ip={ip}&host={domain}",
    )
    assert valid.enabled is True


def test_partial_update_and_persistence(settings_store: SettingsStore, database: Database) -> None:
    settings_store.update({"camera": {"name": "Back Yard"}})
    current = settings_store.get()
    assert current.camera.name == "Back Yard"
    assert current.camera.width == 1280

    settings_store.update(
        {
            "recording": {"mode": "continuous", "segment_minutes": 5},
            "motion": {"sensitivity": 70},
        }
    )
    updated = settings_store.get()
    assert updated.recording.mode == "continuous"
    assert updated.recording.segment_minutes == 5
    assert updated.motion.sensitivity == 70

    reloaded = SettingsStore(database).get()
    assert reloaded.camera.name == "Back Yard"
    assert reloaded.recording.mode == "continuous"


def test_invalid_update_keeps_previous_settings(settings_store: SettingsStore) -> None:
    before = settings_store.get()
    with pytest.raises(ValidationError):
        settings_store.update({"recording": {"segment_minutes": 0}})
    after = settings_store.get()
    assert after.recording.segment_minutes == before.recording.segment_minutes


def test_secret_masking_and_preservation(settings_store: SettingsStore) -> None:
    settings_store.update(
        {
            "alerts": {
                "telegram_token": "123456:secret-token",
                "telegram_chat_id": "42",
            },
            "ddns": {"password": "ddns-secret"},
        }
    )
    public = settings_store.public_dict()
    assert public["settings"]["alerts"]["telegram_token"] == MASK
    assert public["settings"]["ddns"]["password"] == MASK
    assert public["secret_status"]["alerts.telegram_token"] is True
    assert public["secret_status"]["ddns.password"] is True
    assert public["secret_status"]["alerts.smtp_password"] is False
    assert settings_store.get().alerts.telegram_token == "123456:secret-token"

    settings_store.update(
        {
            "alerts": {"telegram_token": MASK},
            "ddns": {"password": MASK},
        }
    )
    assert settings_store.get().alerts.telegram_token == "123456:secret-token"
    assert settings_store.get().ddns.password == "ddns-secret"


def test_clear_secrets(settings_store: SettingsStore) -> None:
    settings_store.update(
        {
            "alerts": {"telegram_token": "token", "telegram_chat_id": "42"},
            "ddns": {"token": "duck-token"},
        }
    )
    settings_store.update(
        {
            "clear_secrets": [
                "alerts.telegram_token",
                "ddns.token",
            ]
        }
    )
    current = settings_store.get()
    assert current.alerts.telegram_token == ""
    assert current.ddns.token == ""

    with pytest.raises(ValueError):
        settings_store.update({"clear_secrets": ["camera.name"]})
    with pytest.raises(ValueError):
        settings_store.update({"clear_secrets": "alerts.telegram_token"})


def test_listener_receives_validated_copy(settings_store: SettingsStore) -> None:
    received: list[RuntimeSettings] = []
    settings_store.subscribe(received.append)
    settings_store.update({"camera": {"name": "Driveway"}})
    assert len(received) == 1
    assert received[0].camera.name == "Driveway"
    assert received[0] is not settings_store.get()

    def failing_listener(_settings: RuntimeSettings) -> None:
        raise RuntimeError("listener failure must not break the update")

    settings_store.subscribe(failing_listener)
    settings_store.update({"camera": {"name": "Side Gate"}})
    assert settings_store.get().camera.name == "Side Gate"


def test_payload_must_be_object(settings_store: SettingsStore) -> None:
    with pytest.raises(ValueError):
        settings_store.update([])  # type: ignore[arg-type]


def test_camera_usb_fallback_and_update_settings(settings_store: SettingsStore) -> None:
    settings = settings_store.get()
    assert settings.camera.auto_fallback is True
    assert settings.secondary_camera.auto_fallback is True
    assert settings.system.update_check_enabled is True
    assert settings.system.update_manifest_url == ""

    updated = settings_store.update(
        {
            "camera": {"source": "9", "auto_fallback": False},
            "system": {
                "update_manifest_url": "https://updates.example.com/latest.json",
                "update_check_enabled": False,
            },
        }
    )
    assert updated.camera.auto_fallback is False
    assert updated.system.update_manifest_url == "https://updates.example.com/latest.json"
    assert updated.system.update_check_enabled is False

    with pytest.raises(ValidationError):
        settings_store.update({"system": {"update_manifest_url": "file:///etc/passwd"}})


def test_camera_night_vision_round_trip(settings_store: SettingsStore) -> None:
    settings_store.update(
        {
            "camera": {
                "night_vision_enabled": True,
                "night_vision_mode": "mono",
                "night_vision_strength": 65,
                "night_vision_threshold": 45,
            }
        }
    )
    camera = settings_store.get().camera
    assert camera.night_vision_enabled is True
    assert camera.night_vision_mode == "mono"
    assert camera.night_vision_strength == 65
    assert camera.night_vision_threshold == 45
    secondary = settings_store.get().secondary_camera
    assert secondary.night_vision_enabled is False


def test_night_vision_defaults_and_validation() -> None:
    settings = RuntimeSettings()
    assert settings.camera.night_vision_enabled is False
    assert settings.camera.night_vision_mode == "auto"
    assert settings.camera.night_vision_strength == 70
    assert settings.camera.night_vision_threshold == 50

    night_profile = default_settings().profiles["night"]
    assert night_profile.night_vision_enabled is True
    assert night_profile.night_vision_strength == 80
    assert night_profile.night_vision_threshold == 60
    assert default_settings().profiles["day"].night_vision_enabled is False

    with pytest.raises(ValidationError):
        CameraV3Settings(night_vision_mode="thermal")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        CameraV3Settings(night_vision_strength=101)
    with pytest.raises(ValidationError):
        CameraV3Settings(night_vision_threshold=121)


def test_legacy_night_profile_is_upgraded(database: Database) -> None:
    stored = {
        "profiles": {
            "night": {
                "id": "night",
                "name": "Night Vision",
                "width": 1280,
                "height": 720,
                "fps": 10,
                "stream_fps": 8,
                "jpeg_quality": 60,
                "low_stream_width": 640,
                "low_stream_fps": 4,
                "low_stream_quality": 50,
            }
        }
    }
    with database.session() as session:
        session.add(Setting(key="runtime", value=json.dumps(stored), updated_at=utcnow()))

    profile = SettingsStore(database).get().profiles["night"]
    assert profile.night_vision_enabled is True
    assert profile.night_vision_mode == "auto"
    assert profile.night_vision_strength == 80
    assert profile.night_vision_threshold == 60


def test_explicit_night_profile_choice_is_preserved(database: Database) -> None:
    stored = {
        "profiles": {
            "night": {
                "id": "night",
                "name": "Night Vision",
                "width": 1280,
                "height": 720,
                "fps": 10,
                "stream_fps": 8,
                "jpeg_quality": 60,
                "low_stream_width": 640,
                "low_stream_fps": 4,
                "low_stream_quality": 50,
                "night_vision_enabled": False,
                "night_vision_strength": 25,
                "night_vision_threshold": 30,
            }
        }
    }
    with database.session() as session:
        session.add(Setting(key="runtime", value=json.dumps(stored), updated_at=utcnow()))

    profile = SettingsStore(database).get().profiles["night"]
    assert profile.night_vision_enabled is False
    assert profile.night_vision_strength == 25
    assert profile.night_vision_threshold == 30


def test_whatsapp_webhook_retries_transient_failure(monkeypatch) -> None:
    from types import SimpleNamespace as _NS

    service = AlertService.__new__(AlertService)
    alerts = AlertSettings(
        whatsapp_enabled=True,
        whatsapp_webhook_url="http://127.0.0.1:5678/webhook/lycandrone-motion",
    )
    calls: list[bytes] = []

    class FakeResponse:
        def __init__(self, status_code: int, text: str = "") -> None:
            self.status_code = status_code
            self.text = text

    class FakeClient:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_exc) -> None:
            return None

        def post(self, _url, content=None, headers=None):
            calls.append(content or b"")
            if len(calls) == 1:
                return FakeResponse(500, '{"ok":false,"error":"Connection Closed"}')
            return FakeResponse(200, '{"ok":true}')

    monkeypatch.setattr("app.alerts.httpx.Client", FakeClient)
    monkeypatch.setattr("app.alerts.time.sleep", lambda _seconds: None)
    service.startup = _NS(public_url="http://127.0.0.1:8080")

    ok, detail = service._send_whatsapp_webhook(
        alerts,
        {"message": "test"},
        "test",
        None,
        event_type="test",
    )
    assert ok is True
    assert "after retry" in detail
    assert len(calls) == 2
    assert calls[0] == calls[1]


def test_whatsapp_webhook_does_not_retry_rejection(monkeypatch) -> None:
    from types import SimpleNamespace as _NS

    service = AlertService.__new__(AlertService)
    alerts = AlertSettings(
        whatsapp_enabled=True,
        whatsapp_webhook_url="http://127.0.0.1:5678/webhook/lycandrone-motion",
    )
    calls: list[int] = []

    class FakeResponse:
        status_code = 401
        text = "invalid signature"

    class FakeClient:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_exc) -> None:
            return None

        def post(self, _url, content=None, headers=None):
            calls.append(1)
            return FakeResponse()

    monkeypatch.setattr("app.alerts.httpx.Client", FakeClient)
    monkeypatch.setattr("app.alerts.time.sleep", lambda _seconds: None)
    service.startup = _NS(public_url="http://127.0.0.1:8080")

    ok, detail = service._send_whatsapp_webhook(alerts, {"message": "test"}, "test", None)
    assert ok is False
    assert "401" in detail
    assert len(calls) == 1


def test_critical_alert_bypasses_cooldown() -> None:
    import threading as _threading
    import time as _time
    from types import SimpleNamespace as _NS

    service = AlertService.__new__(AlertService)
    alerts = AlertSettings(
        whatsapp_enabled=True,
        whatsapp_webhook_url="http://127.0.0.1:5678/webhook/lycandrone-motion",
        cooldown_seconds=300,
    )
    service.settings = _NS(get=lambda: _NS(alerts=alerts))  # type: ignore[attr-defined]
    service._lock = _threading.Lock()
    service._last_alert = _time.monotonic()
    service._pending = set()
    delivered: list[dict] = []
    service._deliver = lambda payload, _alerts: delivered.append(payload)  # type: ignore[method-assign]

    service.handle_motion({"message": "routine"})
    assert delivered == []

    service.handle_motion({"message": "dog collapsed", "priority": "Critical"})
    deadline = _time.monotonic() + 2
    while not delivered and _time.monotonic() < deadline:
        _time.sleep(0.05)
    assert delivered and delivered[0]["priority"] == "Critical"

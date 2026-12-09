"""HTTP and WebSocket integration tests against the simulator-backed app."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from starlette.websockets import WebSocketDisconnect

from app.config import AppPaths
from app.database import Database
from app.models import MotionEvent, Recording
from app.utils import utcnow

ADMIN_PASSWORD = "StrongPass123"
VIEWER_PASSWORD = "GuestPass123"


def auth_headers(csrf: str) -> dict[str, str]:
    return {"X-CSRF-Token": csrf}


def _create_recording(
    database: Database,
    paths: AppPaths,
    *,
    stem: str = "clip",
    status: str = "ready",
    started_at=None,
) -> tuple[int, Path, Path]:
    day = "2026-11-02"
    relative = f"recordings/{day}/{stem}.mp4"
    thumbnail_relative = f"snapshots/recordings/{day}/{stem}.jpg"
    video = paths.data_dir / relative
    thumbnail = paths.data_dir / thumbnail_relative
    video.parent.mkdir(parents=True, exist_ok=True)
    thumbnail.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"video" * 100)
    thumbnail.write_bytes(b"\xff\xd8\xff\xe0" + b"thumb" * 20 + b"\xff\xd9")

    with database.session() as db:
        row = Recording(
            started_at=started_at or utcnow(),
            ended_at=(started_at or utcnow()) + timedelta(seconds=8),
            path=relative,
            thumbnail_path=thumbnail_relative,
            duration_s=8.0,
            size_bytes=video.stat().st_size,
            mode="motion",
            has_audio=True,
            status=status,
            camera_name="Front Door",
        )
        db.add(row)
        db.flush()
        return row.id, video, thumbnail


def _create_event(
    database: Database,
    paths: AppPaths,
    *,
    stem: str = "event",
    recording_id: int | None = None,
    alerted: bool = False,
    occurred_at=None,
) -> tuple[int, Path]:
    day = "2026-11-02"
    relative = f"snapshots/events/{day}/{stem}.jpg"
    snapshot = paths.data_dir / relative
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    snapshot.write_bytes(b"\xff\xd8\xff\xe0" + b"event" * 20 + b"\xff\xd9")

    with database.session() as db:
        row = MotionEvent(
            occurred_at=occurred_at or utcnow(),
            ended_at=(occurred_at or utcnow()) + timedelta(seconds=4),
            area_percent=3.42,
            snapshot_path=relative,
            recording_id=recording_id,
            camera_name="Front Door",
            alert_sent=alerted,
            details='{"threshold_percent": 25.0, "source": "test"}',
        )
        db.add(row)
        db.flush()
        return row.id, snapshot


# --------------------------------------------------------------------- public


def test_healthz_and_security_headers_are_public(client) -> None:
    assert client.get("/", follow_redirects=False).status_code == 303

    response = client.get("/healthz")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert set(payload) == {"status", "version", "uptime_s", "camera_online"}
    assert isinstance(payload["camera_online"], bool)
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert "microphone=(self)" in response.headers["permissions-policy"]
    assert "no-store" in response.headers["cache-control"]

    session = client.get("/api/auth/session").json()
    assert session["authenticated"] is False
    assert session["setup_required"] is True


# ---------------------------------------------------------------------- setup


def test_setup_creates_admin_and_session(admin, paths: AppPaths) -> None:
    client, csrf, user = admin
    assert user["username"] == "admin"
    assert user["role"] == "admin"
    assert not paths.setup_token_file.exists()

    session = client.get("/api/auth/session").json()
    assert session["authenticated"] is True
    assert session["user"]["username"] == "admin"
    assert session["csrf_token"] == csrf
    assert session["csrf_header"] == "x-csrf-token"

    duplicate = client.post(
        "/api/setup",
        json={
            "token": "anything",
            "username": "second",
            "password": "SecondPass123",
            "confirm": "SecondPass123",
        },
    )
    assert duplicate.status_code == 409

    dashboard = client.get("/dashboard")
    assert dashboard.status_code == 200
    assert "Lycandrone Server" in dashboard.text

    root = client.get("/", follow_redirects=False)
    assert root.status_code == 303
    assert root.headers["location"] == "/dashboard"


def test_wizard_token_validation(client, paths: AppPaths) -> None:
    token = paths.setup_token_file.read_text(encoding="utf-8").strip()

    valid = client.get("/api/v3/wizard/token", params={"token": token})
    assert valid.status_code == 200
    assert valid.json() == {"valid": True, "setup_required": True}

    stale = client.get("/api/v3/wizard/token", params={"token": "old-reinstall-token"})
    assert stale.status_code == 200
    assert stale.json() == {"valid": False, "setup_required": True}

    missing = client.get("/api/v3/wizard/token")
    assert missing.status_code == 200
    assert missing.json()["valid"] is False


def test_stale_setup_token_rejected_after_setup(admin, paths: AppPaths) -> None:
    client, _csrf, _user = admin
    assert not paths.setup_token_file.exists()

    # Simulate a token left behind by an interrupted earlier installation.
    paths.setup_token_file.parent.mkdir(parents=True, exist_ok=True)
    paths.setup_token_file.write_text("stale-token\n", encoding="utf-8")

    check = client.get("/api/v3/wizard/token", params={"token": "stale-token"})
    assert check.status_code == 200
    assert check.json() == {"valid": False, "setup_required": False}


def test_login_logout_and_password_change(admin) -> None:
    client, csrf, _user = admin

    changed = client.post(
        "/api/auth/password",
        headers=auth_headers(csrf),
        json={"current": ADMIN_PASSWORD, "new": "NewStrongPass456"},
    )
    assert changed.status_code == 200

    assert client.post("/api/auth/logout", headers=auth_headers(csrf)).status_code == 200
    assert client.get("/api/auth/session").json()["authenticated"] is False

    old = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": ADMIN_PASSWORD},
    )
    assert old.status_code == 401

    login = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "NewStrongPass456"},
    )
    assert login.status_code == 200
    payload = login.json()
    assert payload["csrf_token"]
    assert client.get("/api/status").status_code == 200


def test_login_lockout(admin) -> None:
    client, csrf, _user = admin
    configured = client.put(
        "/api/settings",
        headers=auth_headers(csrf),
        json={"security": {"login_max_attempts": 2, "login_window_minutes": 15}},
    )
    assert configured.status_code == 200, configured.text

    for _ in range(2):
        response = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "WrongPassword123"},
        )
        assert response.status_code == 401

    blocked = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": ADMIN_PASSWORD},
    )
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) > 0


# ------------------------------------------------------------------- settings


def test_settings_csrf_validation_and_masking(admin) -> None:
    client, csrf, _user = admin

    current = client.get("/api/settings")
    assert current.status_code == 200
    assert current.json()["settings"]["camera"]["name"]
    assert "startup" in current.json()
    assert "options" in current.json()

    missing_csrf = client.put("/api/settings", json={"motion": {"sensitivity": 70}})
    assert missing_csrf.status_code == 403

    bad_origin = client.put(
        "/api/settings",
        headers={**auth_headers(csrf), "Origin": "http://evil.example"},
        json={"motion": {"sensitivity": 70}},
    )
    assert bad_origin.status_code == 403

    updated = client.put(
        "/api/settings",
        headers=auth_headers(csrf),
        json={"motion": {"sensitivity": 72}},
    )
    assert updated.status_code == 200
    assert updated.json()["ok"] is True
    assert updated.json()["settings"]["motion"]["sensitivity"] == 72

    invalid = client.put(
        "/api/settings",
        headers=auth_headers(csrf),
        json={"recording": {"segment_minutes": 0}},
    )
    assert invalid.status_code == 400
    assert "segment_minutes" in invalid.json()["detail"]
    assert client.get("/api/settings").json()["settings"]["recording"]["segment_minutes"] == 10

    secret = client.put(
        "/api/settings",
        headers=auth_headers(csrf),
        json={
            "alerts": {
                "telegram_token": "123456:secret-token",
                "telegram_chat_id": "42",
            }
        },
    )
    assert secret.status_code == 200
    assert secret.json()["settings"]["alerts"]["telegram_token"] == "********"
    assert secret.json()["secret_status"]["alerts.telegram_token"] is True


# ----------------------------------------------------------------- recordings


def test_recordings_metadata_media_and_delete(
    admin, database: Database, paths: AppPaths
) -> None:
    client, csrf, _user = admin
    recording_id, video, thumbnail = _create_recording(database, paths, stem="clip")

    listing = client.get("/api/recordings")
    assert listing.status_code == 200
    payload = listing.json()
    assert payload["total"] == 1
    item = payload["items"][0]
    assert item["id"] == recording_id
    assert item["available"] is True
    assert item["has_audio"] is True
    assert item["file_url"] == f"/api/recordings/{recording_id}/file"

    detail = client.get(f"/api/recordings/{recording_id}")
    assert detail.status_code == 200
    assert detail.json()["camera_name"] == "Front Door"

    media = client.get(f"/api/recordings/{recording_id}/file")
    assert media.status_code == 200
    assert media.headers["content-type"].startswith("video/mp4")
    assert media.headers["accept-ranges"] == "bytes"

    partial = client.get(
        f"/api/recordings/{recording_id}/file", headers={"Range": "bytes=0-3"}
    )
    assert partial.status_code == 206
    assert len(partial.content) == 4

    poster = client.get(f"/api/recordings/{recording_id}/thumbnail")
    assert poster.status_code == 200
    assert poster.headers["content-type"] == "image/jpeg"

    download = client.get(f"/api/recordings/{recording_id}/download")
    assert download.status_code == 200
    assert "attachment" in download.headers["content-disposition"]

    deleted = client.delete(
        f"/api/recordings/{recording_id}", headers=auth_headers(csrf)
    )
    assert deleted.status_code == 200
    assert deleted.json()["deleted_files"] == 2
    assert not video.exists()
    assert not thumbnail.exists()
    with database.session() as db:
        assert db.get(Recording, recording_id) is None


def test_unready_recording_cannot_stream_or_be_deleted(admin, database, paths) -> None:
    client, csrf, _user = admin
    recording_id, _video, _thumbnail = _create_recording(
        database, paths, stem="active", status="recording"
    )

    media = client.get(f"/api/recordings/{recording_id}/file")
    assert media.status_code == 409

    delete = client.delete(f"/api/recordings/{recording_id}", headers=auth_headers(csrf))
    assert delete.status_code == 409

    missing = client.get("/api/recordings/999999")
    assert missing.status_code == 404


def test_bulk_recording_delete(admin, database, paths) -> None:
    client, csrf, _user = admin
    first_id, first_video, _ = _create_recording(database, paths, stem="bulk-one")
    second_id, second_video, _ = _create_recording(database, paths, stem="bulk-two")

    response = client.post(
        "/api/recordings/delete",
        headers=auth_headers(csrf),
        json={"ids": [first_id, second_id, "not-an-id"]},
    )
    assert response.status_code == 200
    assert response.json()["deleted"] == 2
    assert not first_video.exists()
    assert not second_video.exists()


# --------------------------------------------------------------------- events


def test_events_lifecycle_and_snapshot(admin, database, paths) -> None:
    client, csrf, _user = admin
    recording_id, _video, _thumbnail = _create_recording(database, paths, stem="event-clip")
    event_id, snapshot = _create_event(
        database, paths, stem="motion", recording_id=recording_id, alerted=True
    )
    old_event_id, _old_snapshot = _create_event(
        database,
        paths,
        stem="old-motion",
        occurred_at=utcnow() - timedelta(days=2),
    )

    listing = client.get("/api/events")
    assert listing.status_code == 200
    payload = listing.json()
    assert payload["total"] == 2
    assert payload["summary"]["alerted"] == 1
    assert payload["motion"]["enabled"] is False

    only_alerted = client.get("/api/events", params={"alerted": "yes"})
    assert only_alerted.status_code == 200
    assert only_alerted.json()["total"] == 1
    assert only_alerted.json()["items"][0]["id"] == event_id

    detail = client.get(f"/api/events/{event_id}")
    assert detail.status_code == 200
    assert detail.json()["recording"]["id"] == recording_id
    assert detail.json()["snapshot_url"] == f"/api/events/{event_id}/snapshot"

    image = client.get(f"/api/events/{event_id}/snapshot")
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/jpeg"

    download = client.get(f"/api/events/{event_id}/snapshot/download")
    assert download.status_code == 200
    assert "attachment" in download.headers["content-disposition"]

    deleted = client.delete(f"/api/events/{event_id}", headers=auth_headers(csrf))
    assert deleted.status_code == 200
    assert not snapshot.exists()
    assert client.get(f"/api/events/{event_id}").status_code == 404

    bulk = client.post(
        "/api/events/delete",
        headers=auth_headers(csrf),
        json={"ids": [old_event_id]},
    )
    assert bulk.status_code == 200
    assert bulk.json()["deleted"] == 1


# ---------------------------------------------------------------------- users


def test_user_management_and_viewer_permissions(admin) -> None:
    client, csrf, admin_user = admin

    created = client.post(
        "/api/users",
        headers=auth_headers(csrf),
        json={"username": "viewer", "password": VIEWER_PASSWORD, "role": "viewer"},
    )
    assert created.status_code == 200
    viewer = created.json()["user"]
    assert viewer["role"] == "viewer"

    duplicate = client.post(
        "/api/users",
        headers=auth_headers(csrf),
        json={"username": "viewer", "password": "OtherPass1234", "role": "viewer"},
    )
    assert duplicate.status_code == 400

    users = client.get("/api/users")
    assert users.status_code == 200
    assert len(users.json()["items"]) == 2

    demote_last_admin = client.patch(
        f"/api/users/{admin_user['id']}",
        headers=auth_headers(csrf),
        json={"role": "viewer"},
    )
    assert demote_last_admin.status_code == 400

    delete_self = client.delete(
        f"/api/users/{admin_user['id']}", headers=auth_headers(csrf)
    )
    assert delete_self.status_code == 400

    assert client.post("/api/auth/logout", headers=auth_headers(csrf)).status_code == 200
    login = client.post(
        "/api/auth/login",
        json={"username": "viewer", "password": VIEWER_PASSWORD},
    )
    assert login.status_code == 200
    viewer_csrf = login.json()["csrf_token"]

    assert client.get("/api/users").status_code == 403
    assert client.get("/api/logs/files").status_code == 403
    forbidden_settings = client.put(
        "/api/settings",
        headers=auth_headers(viewer_csrf),
        json={"motion": {"sensitivity": 50}},
    )
    assert forbidden_settings.status_code == 403

    assert client.get("/api/recordings").status_code == 200
    assert client.get("/api/events").status_code == 200
    assert client.get("/api/status").status_code == 200


# --------------------------------------------------------------------- system


def test_system_logs_and_audit(admin) -> None:
    client, csrf, _user = admin

    status = client.get("/api/status")
    assert status.status_code == 200
    status_payload = status.json()
    for key in ("camera", "cameras", "audio", "recording", "hub", "disk", "network", "environment"):
        assert key in status_payload
    assert status_payload["ok"] is True
    assert [camera["camera_id"] for camera in status_payload["cameras"]] == [
        "primary",
        "secondary",
        "camera3",
        "camera4",
    ]
    assert "camera_metrics" in status_payload
    assert "ai" in status_payload
    assert "cameras" in status_payload["camera_metrics"]
    assert "architectures" in status_payload["ai"]

    info = client.get("/api/system/info")
    assert info.status_code == 200
    info_payload = info.json()
    assert info_payload["health"]["database"] is True
    assert "camera_metrics" in info_payload
    assert "ai" in info_payload

    network = client.get("/api/system/network")
    assert network.status_code == 200
    assert "network" in network.json()
    assert "ddns" in network.json()

    qr = client.get("/api/system/qr.svg", params={"target": "local"})
    assert qr.status_code == 200
    assert qr.headers["content-type"].startswith("image/svg+xml")
    assert qr.headers["x-qr-target"]
    assert "<svg" in qr.text

    cleanup = client.post("/api/system/cleanup", headers=auth_headers(csrf))
    assert cleanup.status_code == 200
    assert cleanup.json()["ok"] is True

    files = client.get("/api/logs/files")
    assert files.status_code == 200
    names = [item["name"] for item in files.json()["items"]]
    assert "app.log" in names

    tail = client.get("/api/logs", params={"file": "app.log", "lines": 10})
    assert tail.status_code == 200
    assert tail.json()["file"] == "app.log"

    traversal = client.get("/api/logs", params={"file": "../app.log"})
    assert traversal.status_code == 400

    download = client.get("/api/logs/download", params={"file": "app.log"})
    assert download.status_code == 200
    assert "attachment" in download.headers["content-disposition"]

    audit = client.get("/api/audit")
    assert audit.status_code == 200
    actions = [item["action"] for item in audit.json()["items"]]
    assert "setup.completed" in actions


def test_v3_camera_metrics_and_ai_endpoints(admin) -> None:
    client, _csrf, _user = admin

    metrics = client.get("/api/v3/cameras/metrics", params={"include_history": "true"})
    assert metrics.status_code == 200
    payload = metrics.json()
    assert "summary" in payload and "cameras" in payload
    assert payload["summary"]["camera_count"] == len(payload["cameras"])
    assert {"primary", "secondary"} <= {item["id"] for item in payload["cameras"]}
    primary = next(item for item in payload["cameras"] if item["id"] == "primary")
    assert "cpu_percent" in primary["resources"]
    assert "memory_bytes" in primary["resources"]
    assert isinstance(primary["history"], list)

    models = client.get("/api/v3/ai/models")
    assert models.status_code == 200
    model_payload = models.json()
    assert isinstance(model_payload.get("models"), list)
    assert "architectures" in model_payload
    assert "model_details" in model_payload

    architectures = client.get("/api/v3/ai/architectures")
    assert architectures.status_code == 200
    architecture_ids = {item["id"] for item in architectures.json()["architectures"]}
    assert {"yolo", "efficientdet", "sam"} <= architecture_ids


# ----------------------------------------------------------------- websocket


def test_stream_status_and_snapshot_camera_selection(admin) -> None:
    client, _csrf, _user = admin

    stream_status = client.get("/api/stream/status")
    assert stream_status.status_code == 200
    payload = stream_status.json()
    assert [camera["camera_id"] for camera in payload["cameras"]] == ["primary", "secondary", "camera3", "camera4"]
    assert payload["secondary_camera"]["enabled"] is False
    assert payload["secondary_camera"]["online"] is False

    primary = client.get("/api/stream/snapshot.jpg")
    assert primary.status_code == 200
    assert primary.headers["content-type"] == "image/jpeg"

    secondary = client.get("/api/stream/snapshot.jpg", params={"camera": "secondary"})
    assert secondary.status_code == 503

    invalid = client.get("/api/stream/snapshot.jpg", params={"camera": "front"})
    assert invalid.status_code == 400


def test_websocket_requires_a_session(client) -> None:
    with pytest.raises(WebSocketDisconnect) as excinfo:
        with client.websocket_connect("/ws/live?profile=lo&audio=false"):
            pass
    assert excinfo.value.code == 4401


def test_websocket_hello_and_protocol(admin) -> None:
    client, _csrf, user = admin

    with client.websocket_connect("/ws/live?profile=lo&audio=false") as websocket:
        hello = websocket.receive_json()
        assert hello["type"] == "hello"
        assert hello["profile"] == "lo"
        assert hello["viewer_id"]
        assert hello["camera"]["name"]
        assert [camera["camera_id"] for camera in hello["cameras"]] == ["primary", "secondary", "camera3", "camera4"]
        assert hello["cameras"][0]["enabled"] is True
        assert hello["cameras"][1]["enabled"] is False
        assert hello["protocol"] == {
            "video": "V:B>dQ",
            "audio": "A:>dI",
            "sample_rate": 16000,
        }
        assert hello["audio"]["sample_rate"] == 16000

    assert user["username"] == "admin"

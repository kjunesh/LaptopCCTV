"""Shared pytest fixtures.

Every test gets its own data directory, SQLite database and FastAPI app.  The
camera is switched to the built-in simulator and recording/audio are disabled so
the suite does not depend on hardware.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from typing import Iterator, Tuple

# bcrypt cost 4 keeps authentication tests fast.  This must be set before
# app.security is imported anywhere in the test session.
os.environ["LAPTOP_CCTV_BCRYPT_ROUNDS"] = "4"

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import pytest
from fastapi.testclient import TestClient

from app.config import AppPaths, StartupConfig, load_startup_config
from app.database import Database
from app.main import create_app
from app.settings_store import SettingsStore

_ENV_KEYS = (
    "LAPTOP_CCTV_CONFIG",
    "LAPTOP_CCTV_HOST",
    "LAPTOP_CCTV_PORT",
    "LAPTOP_CCTV_DATA_DIR",
    "LAPTOP_CCTV_DATABASE_URL",
    "LAPTOP_CCTV_LOG_LEVEL",
    "LAPTOP_CCTV_PUBLIC_URL",
    "LAPTOP_CCTV_TRUST_PROXY",
    "LAPTOP_CCTV_ALLOWED_HOSTS",
    "LAPTOP_CCTV_TLS_ENABLED",
    "LAPTOP_CCTV_TLS_CERT",
    "LAPTOP_CCTV_TLS_KEY",
)


@pytest.fixture()
def app_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[StartupConfig, AppPaths]:
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    data_dir = tmp_path / "data"
    config_path = config_dir / "config.json"
    config_path.write_text(
        json.dumps(
            {
                "host": "127.0.0.1",
                "port": 8080,
                "data_dir": str(data_dir),
                "log_level": "WARNING",
                "public_url": "",
                "allowed_hosts": ["*"],
                "tls": {"enabled": False, "certfile": "", "keyfile": ""},
            }
        ),
        encoding="utf-8",
    )
    return load_startup_config(config_path)


@pytest.fixture()
def startup(app_config: Tuple[StartupConfig, AppPaths]) -> StartupConfig:
    return app_config[0]


@pytest.fixture()
def paths(app_config: Tuple[StartupConfig, AppPaths]) -> AppPaths:
    return app_config[1]


@pytest.fixture()
def database(paths: AppPaths) -> Iterator[Database]:
    db = Database(paths.database_url)
    db.create_schema()
    try:
        yield db
    finally:
        db.dispose()


@pytest.fixture()
def settings_store(database: Database) -> SettingsStore:
    return SettingsStore(database)


def _reset_logging() -> None:
    """Give each app test a fresh log file in its own temp data directory."""

    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass
    if hasattr(root, "_laptop_cctv_configured"):
        delattr(root, "_laptop_cctv_configured")


@pytest.fixture()
def client(
    settings_store: SettingsStore,
    app_config: Tuple[StartupConfig, AppPaths],
) -> Iterator[TestClient]:
    startup_config, app_paths = app_config
    settings_store.update(
        {
            "camera": {"source": "simulator", "fps": 10, "stream_fps": 5},
            "motion": {"enabled": False},
            "recording": {"mode": "off"},
            "audio": {"enabled": False},
            "security": {"ip_whitelist": []},
        }
    )
    _reset_logging()
    app = create_app(startup_config, app_paths)
    with TestClient(app) as test_client:
        yield test_client


def create_admin(client: TestClient, paths: AppPaths) -> Tuple[str, dict]:
    """Complete first-run setup and return (csrf_token, user dict)."""

    token = paths.setup_token_file.read_text(encoding="utf-8").strip()
    response = client.post(
        "/api/setup",
        json={
            "token": token,
            "username": "admin",
            "password": "StrongPass123",
            "confirm": "StrongPass123",
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    return payload["csrf_token"], payload["user"]


@pytest.fixture()
def admin(client: TestClient, paths: AppPaths) -> Tuple[TestClient, str, dict]:
    csrf, user = create_admin(client, paths)
    return client, csrf, user


def auth_headers(csrf: str) -> dict[str, str]:
    return {"X-CSRF-Token": csrf}

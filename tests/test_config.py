"""Tests for startup configuration, paths, environment overrides and tokens."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.config import (
    PROJECT_ROOT,
    ConfigError,
    clear_setup_token,
    get_or_create_setup_token,
    is_https,
    load_startup_config,
    local_base_url,
    public_base_url,
)
from app.config import AppPaths, StartupConfig


def _write_config(path: Path, **overrides) -> None:
    data = {
        "host": "127.0.0.1",
        "port": 8080,
        "data_dir": str(path.parent.parent / "data"),
        "log_level": "INFO",
        "trust_proxy": False,
        "public_url": "",
        "allowed_hosts": ["*"],
        "tls": {"enabled": False, "certfile": "", "keyfile": ""},
    }
    data.update(overrides)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_missing_config_is_created(tmp_path, monkeypatch) -> None:
    for key in ("LAPTOP_CCTV_PORT", "LAPTOP_CCTV_DATA_DIR", "LAPTOP_CCTV_HOST"):
        monkeypatch.delenv(key, raising=False)
    config_path = tmp_path / "config" / "config.json"
    startup, paths = load_startup_config(config_path)
    assert config_path.is_file()
    assert startup.port == 8080
    assert startup.host == "0.0.0.0"
    assert paths.data_dir == PROJECT_ROOT
    assert paths.startup_config == config_path
    assert paths.database_file is not None
    assert paths.database_file.name == "laptop_cctv.db"
    assert paths.config_dir.is_dir()
    assert paths.recordings_dir.is_dir()


def test_environment_overrides(tmp_path, monkeypatch) -> None:
    config_path = tmp_path / "config" / "config.json"
    _write_config(config_path)
    monkeypatch.setenv("LAPTOP_CCTV_HOST", "10.0.0.9")
    monkeypatch.setenv("LAPTOP_CCTV_PORT", "9099")
    monkeypatch.setenv("LAPTOP_CCTV_LOG_LEVEL", "debug")
    monkeypatch.setenv("LAPTOP_CCTV_PUBLIC_URL", "https://cctv.example.net")
    monkeypatch.setenv("LAPTOP_CCTV_TRUST_PROXY", "yes")
    monkeypatch.setenv("LAPTOP_CCTV_ALLOWED_HOSTS", "cctv.example.net, localhost")

    startup, _paths = load_startup_config(config_path)
    assert startup.host == "10.0.0.9"
    assert startup.port == 9099
    assert startup.log_level == "DEBUG"
    assert startup.public_url == "https://cctv.example.net"
    assert startup.trust_proxy is True
    assert startup.allowed_hosts == ["cctv.example.net", "localhost"]


def test_custom_database_url(tmp_path) -> None:
    config_path = tmp_path / "config" / "config.json"
    _write_config(config_path, database_url="sqlite:///:memory:")
    startup, paths = load_startup_config(config_path)
    assert startup.database_url == "sqlite:///:memory:"
    assert paths.database_url == "sqlite:///:memory:"
    assert paths.database_file is None


def test_invalid_json_raises(tmp_path) -> None:
    config_path = tmp_path / "config" / "config.json"
    config_path.parent.mkdir(parents=True)
    config_path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_startup_config(config_path)


def test_invalid_log_level_raises(tmp_path) -> None:
    config_path = tmp_path / "config" / "config.json"
    _write_config(config_path, log_level="LOUD")
    with pytest.raises(ConfigError):
        load_startup_config(config_path)


def test_tls_requires_existing_files(tmp_path) -> None:
    config_path = tmp_path / "config" / "config.json"
    _write_config(
        config_path,
        tls={
            "enabled": True,
            "certfile": "missing.crt",
            "keyfile": "missing.key",
        },
    )
    with pytest.raises(ConfigError):
        load_startup_config(config_path)


def test_tls_paths_are_resolved(tmp_path) -> None:
    config_path = tmp_path / "config" / "config.json"
    config_path.parent.mkdir(parents=True)
    cert = config_path.parent / "server.crt"
    key = config_path.parent / "server.key"
    cert.write_text("cert", encoding="utf-8")
    key.write_text("key", encoding="utf-8")
    _write_config(
        config_path,
        tls={"enabled": True, "certfile": "server.crt", "keyfile": "server.key"},
    )
    startup, _paths = load_startup_config(config_path)
    assert startup.tls.enabled is True
    assert Path(startup.tls.certfile) == cert.resolve()
    assert Path(startup.tls.keyfile) == key.resolve()
    assert is_https(startup) is True


def test_base_urls() -> None:
    startup = StartupConfig(host="0.0.0.0", port=8080, public_url="https://cctv.example.net/")
    assert local_base_url(startup) == "http://127.0.0.1:8080"
    assert public_base_url(startup) == "https://cctv.example.net"
    assert is_https(startup) is True

    plain = StartupConfig(host="192.168.1.20", port=9000)
    assert local_base_url(plain) == "http://192.168.1.20:9000"
    assert public_base_url(plain) == "http://192.168.1.20:9000"
    assert is_https(plain) is False


def test_setup_token_roundtrip(paths: AppPaths) -> None:
    token = get_or_create_setup_token(paths)
    assert token
    assert get_or_create_setup_token(paths) == token
    assert paths.setup_token_file.read_text(encoding="utf-8").strip() == token
    clear_setup_token(paths)
    assert not paths.setup_token_file.exists()

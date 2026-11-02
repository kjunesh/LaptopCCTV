"""Tests for password hashing, users, setup token, login throttling and IP/origin checks."""

from __future__ import annotations

import pytest

from app.config import AppPaths, StartupConfig
from app.database import Database
from app.security import (
    SecurityService,
    hash_password,
    token_hash,
    validate_password_strength,
    verify_password,
)
from app.settings_store import SettingsStore


@pytest.fixture()
def security(
    database: Database,
    settings_store: SettingsStore,
    startup: StartupConfig,
    paths: AppPaths,
) -> SecurityService:
    return SecurityService(database, startup, paths, settings_store)


def test_password_hash_and_verify() -> None:
    stored = hash_password("CorrectHorse123")
    assert stored != "CorrectHorse123"
    assert stored.startswith("$2")
    assert verify_password("CorrectHorse123", stored) is True
    assert verify_password("wrong-password", stored) is False
    assert verify_password("CorrectHorse123", "not-a-bcrypt-hash") is False
    assert hash_password("CorrectHorse123") != stored


def test_password_policy() -> None:
    validate_password_strength("GoodPass123", "admin")
    with pytest.raises(ValueError):
        validate_password_strength("Short1", "admin")
    with pytest.raises(ValueError):
        validate_password_strength("allletters", "admin")
    with pytest.raises(ValueError):
        validate_password_strength("1234567890", "admin")
    with pytest.raises(ValueError):
        validate_password_strength("Admin123456", "admin")
    with pytest.raises(ValueError):
        validate_password_strength("A1" + "x" * 127, "admin")


def test_token_hash_deterministic() -> None:
    assert token_hash("abc") == token_hash("abc")
    assert token_hash("abc") != token_hash("abd")
    assert len(token_hash("abc")) == 64


def test_setup_token_and_users(security: SecurityService, paths: AppPaths) -> None:
    assert security.has_users() is False
    assert security.user_count() == 0

    token = security.setup_token()
    assert paths.setup_token_file.read_text(encoding="utf-8").strip() == token
    assert security.validate_setup_token(token) is True
    assert security.validate_setup_token("wrong") is False

    user = security.create_user("admin", "StrongPass123", role="admin", must_be_first=True)
    assert user.id > 0
    assert user.role == "admin"
    assert security.has_users() is True

    # The token is no longer valid once a user exists.
    assert security.validate_setup_token(token) is False

    with pytest.raises(ValueError):
        security.create_user("ADMIN", "AnotherPass123", role="admin")
    with pytest.raises(ValueError):
        security.create_user("second", "AnotherPass123", role="admin", must_be_first=True)

    viewer = security.create_user("viewer", "GuestPass123", role="viewer")
    assert viewer.role == "viewer"
    assert security.user_count() == 2


def test_first_user_is_forced_to_admin(security: SecurityService) -> None:
    user = security.create_user("first", "InitialPass123", role="viewer")
    assert user.role == "admin"


def test_login_throttling(security: SecurityService, settings_store: SettingsStore) -> None:
    settings_store.update(
        {"security": {"login_max_attempts": 3, "login_window_minutes": 15}}
    )
    ip = "203.0.113.50"
    assert security.login_retry_after(ip) == 0
    security.record_login(ip, "admin", False)
    security.record_login(ip, "admin", False)
    assert security.login_retry_after(ip) == 0
    security.record_login(ip, "admin", False)
    assert security.login_retry_after(ip) > 0

    # A successful login clears failures for that IP.
    security.record_login(ip, "admin", True)
    assert security.login_retry_after(ip) == 0


def test_ip_allow_list(security: SecurityService, settings_store: SettingsStore) -> None:
    assert security.ip_allowed("8.8.8.8") is True  # empty list allows all
    settings_store.update(
        {"security": {"ip_whitelist": ["10.0.0.0/8", "192.168.1.5"]}}
    )
    assert security.ip_allowed("10.1.2.3") is True
    assert security.ip_allowed("192.168.1.5") is True
    assert security.ip_allowed("::ffff:10.1.2.3") is True
    assert security.ip_allowed("8.8.8.8") is False
    assert security.ip_allowed("not-an-ip") is False
    assert security.ip_allowed("127.0.0.1") is True
    assert security.ip_allowed("::1") is True


def test_origin_checks(security: SecurityService) -> None:
    assert security.origin_allowed("", "127.0.0.1:8080") is True
    assert security.origin_allowed("http://127.0.0.1:8080", "127.0.0.1:8080") is True
    assert security.origin_allowed("https://127.0.0.1:8080", "127.0.0.1:8080") is True
    assert security.origin_allowed("http://evil.example", "127.0.0.1:8080") is False
    assert security.origin_allowed("not a url", "127.0.0.1:8080") is False


def test_public_url_enables_secure_cookie_and_origin(
    database: Database,
    settings_store: SettingsStore,
    paths: AppPaths,
) -> None:
    service = SecurityService(
        database,
        StartupConfig(host="127.0.0.1", port=8080, public_url="https://cctv.example.test"),
        paths,
        settings_store,
    )
    assert service.cookie_secure is True
    assert service.origin_allowed("https://cctv.example.test", "127.0.0.1:8080") is True
    assert service.origin_allowed("https://evil.example", "127.0.0.1:8080") is False
    assert service.origin_allowed("https://cctv.example.test:8443", "127.0.0.1:8080") is False

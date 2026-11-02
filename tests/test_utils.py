"""Tests for shared formatting, parsing and filesystem helpers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.utils import (
    client_ip_from_headers,
    format_bytes,
    format_duration,
    iso_utc,
    parse_camera_source,
    tail_lines,
    timestamp_slug,
    unique_path,
    validate_camera_name,
)


def test_format_bytes() -> None:
    assert format_bytes(None) == "0 B"
    assert format_bytes(0) == "0 B"
    assert format_bytes(512) == "512 B"
    assert format_bytes(1536) == "1.5 KB"
    assert format_bytes(1024**2) == "1.0 MB"
    assert format_bytes(1024**3) == "1.0 GB"


def test_format_duration() -> None:
    assert format_duration(None) == "0:00"
    assert format_duration(-5) == "0:00"
    assert format_duration(0) == "0:00"
    assert format_duration(65) == "1:05"
    assert format_duration(3661) == "1:01:01"


def test_iso_utc() -> None:
    assert iso_utc(None) is None
    assert iso_utc(datetime(2026, 1, 2, 3, 4, 5)) == "2026-01-02T03:04:05Z"
    aware = datetime(2026, 1, 2, 5, 4, 5, tzinfo=timezone(timedelta(hours=2)))
    assert iso_utc(aware) == "2026-01-02T03:04:05Z"


def test_parse_camera_source() -> None:
    assert parse_camera_source("0") == 0
    assert parse_camera_source(" 12 ") == 12
    assert parse_camera_source("simulator") == "simulator"
    assert parse_camera_source("SIMULATED") == "simulator"
    assert parse_camera_source("demo") == "simulator"
    assert parse_camera_source("rtsp://user:pass@10.0.0.5:554/stream") == (
        "rtsp://user:pass@10.0.0.5:554/stream"
    )
    assert parse_camera_source("http://camera.local/video.mjpg") == "http://camera.local/video.mjpg"

    with pytest.raises(ValueError):
        parse_camera_source("33")
    with pytest.raises(ValueError):
        parse_camera_source("not-a-camera")
    with pytest.raises(ValueError):
        parse_camera_source("rtsp://")


def test_validate_camera_name() -> None:
    assert validate_camera_name(" Front Door (1) ") == "Front Door (1)"
    assert validate_camera_name("cam_01") == "cam_01"
    with pytest.raises(ValueError):
        validate_camera_name("")
    with pytest.raises(ValueError):
        validate_camera_name("bad/name")
    with pytest.raises(ValueError):
        validate_camera_name("x" * 61)


def test_client_ip_from_headers() -> None:
    headers = {"x-forwarded-for": "203.0.113.9, 10.0.0.1", "x-real-ip": "203.0.113.10"}
    assert client_ip_from_headers(headers, "10.0.0.5", False) == "10.0.0.5"
    assert client_ip_from_headers(headers, "10.0.0.5", True) == "203.0.113.9"
    assert client_ip_from_headers({}, "", True) == ""


def test_tail_lines(tmp_path) -> None:
    path = tmp_path / "app.log"
    path.write_text("\n".join(f"line {i}" for i in range(1, 8)) + "\n", encoding="utf-8")
    assert tail_lines(path, 2) == ["line 6", "line 7"]
    assert tail_lines(path, 100) == [f"line {i}" for i in range(1, 8)]
    assert tail_lines(tmp_path / "missing.log", 10) == []


def test_unique_path_and_timestamp_slug(tmp_path) -> None:
    first = unique_path(tmp_path, "clip", ".mp4")
    assert first.name == "clip.mp4"
    first.write_bytes(b"x")
    second = unique_path(tmp_path, "clip", ".mp4")
    assert second.name == "clip_2.mp4"
    assert timestamp_slug(datetime(2026, 11, 2, 22, 1, 17)) == "2026-11-02_22-01-17"

"""End-to-end smoke test against a running Laptop CCTV instance.

Usage:
    python scripts/smoke_test.py [base_url]
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8099").rstrip("/")
TOKEN_FILE = ROOT / "config" / "setup_token.txt"
USERNAME = os.environ.get("LAPTOP_CCTV_SMOKE_USER", "smokeadmin")
PASSWORD = os.environ.get("LAPTOP_CCTV_SMOKE_PASS", "SmokeTest12345")


def fail(message: str) -> None:
    print(f"FAIL: {message}")
    raise SystemExit(1)


def check(response: httpx.Response, path: str, expected: int = 200) -> httpx.Response:
    if response.status_code != expected:
        fail(f"{path} returned {response.status_code}: {response.text[:300]}")
    print(f"OK   {path} -> {response.status_code}")
    return response


with httpx.Client(base_url=BASE, follow_redirects=False, timeout=30.0) as client:
    check(client.get("/healthz"), "/healthz")
    session = check(client.get("/api/auth/session"), "/api/auth/session").json()
    print("     session before setup:", session)
    check(client.get("/setup"), "/setup", 200 if session.get("setup_required") else 303)

    if session.get("setup_required"):
        token = TOKEN_FILE.read_text(encoding="utf-8").strip()
        created = check(
            client.post(
                "/api/setup",
                json={"token": token, "username": USERNAME, "password": PASSWORD, "confirm": PASSWORD},
            ),
            "/api/setup",
        )
        print("     setup:", created.json())

    login = check(
        client.post("/api/auth/login", json={"username": USERNAME, "password": PASSWORD}),
        "/api/auth/login",
    )
    print("     login:", login.json())
    page = check(client.get("/dashboard"), "/dashboard").text
    csrf_match = re.search(r'<meta name="csrf-token" content="([^"]+)"', page)
    if not csrf_match:
        fail("CSRF meta tag missing from dashboard")
    csrf = csrf_match.group(1)
    headers = {"X-CSRF-Token": csrf}

    for path in (
        "/recordings",
        "/events",
        "/settings",
        "/users",
        "/logs",
        "/system",
    ):
        check(client.get(path), path)

    status = check(client.get("/api/status"), "/api/status").json()
    print("     camera:", status["camera"]["online"], status["camera"]["name"], status["camera"]["source"])
    for camera in status.get("cameras", []):
        print(
            "     feed:",
            camera["camera_id"],
            "enabled" if camera.get("enabled") else "disabled",
            "online" if camera.get("online") else "offline",
            camera.get("name"),
            camera.get("source"),
        )
    print("     recording:", status["recording"])
    print("     disk free:", status["disk"]["free_human"])

    settings = check(client.get("/api/settings"), "/api/settings").json()
    print("     settings keys:", sorted(settings["settings"].keys()))
    print("     secret mask:", settings.get("mask"), "status:", settings.get("secret_status"))

    users = check(client.get("/api/users"), "/api/users").json()
    check(client.get("/api/events"), "/api/events")
    check(client.get("/api/recordings"), "/api/recordings")
    check(client.get("/api/logs/files"), "/api/logs/files")
    check(client.get("/api/logs?file=app.log&lines=20"), "/api/logs")
    check(client.get("/api/audit"), "/api/audit")
    info = check(client.get("/api/system/info"), "/api/system/info").json()
    print("     health:", info["health"])
    print("     traffic:", info["traffic"]["sent_human"], "sent /", info["traffic"]["received_human"], "received")
    print("     retention:", info["retention"])
    network = check(client.get("/api/system/network"), "/api/system/network").json()
    print("     lan:", network["network"]["lan_url"], "public:", network["network"]["public_url"])
    check(client.get("/api/system/qr.svg?target=lan"), "/api/system/qr.svg")

    snapshot = client.get("/api/stream/snapshot.jpg")
    if snapshot.status_code != 200 or not snapshot.content.startswith(b"\xff\xd8"):
        fail(f"snapshot failed ({snapshot.status_code}, {len(snapshot.content)} bytes)")
    print(f"OK   /api/stream/snapshot.jpg -> {len(snapshot.content)} bytes JPEG")

    secondary = next(
        (camera for camera in status.get("cameras", []) if camera.get("camera_id") == "secondary"),
        None,
    )
    if secondary and secondary.get("enabled"):
        secondary_snapshot = client.get("/api/stream/snapshot.jpg", params={"camera": "secondary"})
        if secondary_snapshot.status_code != 200 or not secondary_snapshot.content.startswith(b"\xff\xd8"):
            fail(
                "secondary snapshot failed "
                f"({secondary_snapshot.status_code}, {len(secondary_snapshot.content)} bytes)"
            )
        print(f"OK   secondary snapshot -> {len(secondary_snapshot.content)} bytes JPEG")

    users_payload = check(client.get("/api/users"), "/api/users").json()
    print("     users:", [(u["username"], u["role"]) for u in users_payload["items"]])

    # Mutations require CSRF and must be rejected without it.
    check(client.post("/api/camera/restart"), "/api/camera/restart without CSRF", 403)
    check(client.post("/api/camera/restart", headers=headers), "/api/camera/restart")

    # Logout and verify the session is gone.
    check(client.post("/api/auth/logout", headers=headers), "/api/auth/logout")
    check(client.get("/api/status"), "/api/status after logout", 401)
    check(client.get("/login"), "/login after logout")

print("\nAll HTTP smoke checks passed.")

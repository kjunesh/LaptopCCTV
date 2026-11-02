"""Inspect recordings, events and logs on a running instance (admin)."""

from __future__ import annotations

import json
import sys

import httpx

BASE = "http://127.0.0.1:8099"
USERNAME = "smokeadmin"
PASSWORD = "SmokeTest12345"

with httpx.Client(base_url=BASE, timeout=30.0) as client:
    client.post("/api/auth/login", json={"username": USERNAME, "password": PASSWORD}).raise_for_status()
    for path in ("/api/recordings?page=1&page_size=5", "/api/events?page=1&page_size=5", "/api/status"):
        response = client.get(path)
        print(path, response.status_code)
        print(json.dumps(response.json(), indent=2)[:4000])
        print()

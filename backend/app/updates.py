"""Internet reachability and release update checks.

The update source is deliberately configurable: the server is often installed
on a private network and the operator may host a manifest on their own web
server.  Both a small custom manifest and the GitHub releases API shape are
accepted.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

from . import __version__
from .settings_store import SettingsStore
from .utils import iso_utc, utcnow

LOG = logging.getLogger("laptopcctv.updates")

_CACHE_SECONDS = 300
_INTERNET_TARGETS = (
    "https://1.1.1.1/cdn-cgi/trace",
    "https://www.microsoft.com/",
)
_USER_AGENT = f"LycandroneServer/{__version__}"


def version_key(value: Optional[str]) -> Optional[tuple[int, int, int]]:
    """Turn ``v1.2.3`` (or ``1.2``) into a comparable tuple."""

    if not value:
        return None
    match = re.search(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", str(value).strip())
    if not match:
        return None
    return tuple(int(part or 0) for part in match.groups())  # type: ignore[return-value]


def update_available(latest: Optional[str], current: Optional[str] = None) -> bool:
    latest_key = version_key(latest)
    current_key = version_key(current or __version__)
    if latest_key is None or current_key is None:
        return False
    return latest_key > current_key


def normalize_manifest(payload: Any) -> dict[str, Any]:
    """Read either a GitHub release object or a compact custom manifest."""

    if not isinstance(payload, dict):
        raise ValueError("Update manifest must be a JSON object")

    version = payload.get("version") or payload.get("latest_version") or payload.get("tag_name")
    notes = payload.get("notes") or payload.get("release_notes") or payload.get("body") or ""
    download = payload.get("download_url") or ""
    published = payload.get("published_at") or payload.get("date") or ""

    # GitHub's release object has both an API ``url`` and an ``html_url`` for
    # the release page.  Prefer the actual installer asset, then the release
    # page, and only use ``url`` as a download link for compact custom
    # manifests that have no assets or release page.
    assets = payload.get("assets")
    if isinstance(assets, list) and not download:
        preferred = next(
            (
                asset.get("browser_download_url")
                for asset in assets
                if isinstance(asset, dict)
                and str(asset.get("name", "")).lower().endswith((".exe", ".msi"))
                and asset.get("browser_download_url")
            ),
            None,
        )
        if not preferred:
            preferred = next(
                (
                    asset.get("browser_download_url")
                    for asset in assets
                    if isinstance(asset, dict) and asset.get("browser_download_url")
                ),
                None,
            )
        download = preferred or ""
    if not download:
        download = payload.get("html_url") or ""
    if not download:
        download = payload.get("url") or ""

    if download:
        parsed = urlparse(str(download))
        if parsed.scheme.lower() not in {"http", "https"}:
            download = ""

    return {
        "latest_version": str(version).strip() if version else "",
        "download_url": str(download).strip(),
        "notes": str(notes).strip()[:4000],
        "published_at": str(published).strip() if published else "",
        "sha256": str(payload.get("sha256") or "").strip()[:128],
    }


class UpdateService:
    """Checks internet reachability and the configured release manifest."""

    def __init__(self, settings: SettingsStore, timeout: float = 6.0) -> None:
        self._settings = settings
        self._timeout = timeout
        self._lock = threading.Lock()
        self._cache: Optional[dict[str, Any]] = None
        self._cached_at = 0.0

    def check(self, force: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            if self._cache is not None and not force and now - self._cached_at < _CACHE_SECONDS:
                return dict(self._cache)
        result = self._collect(force=force)
        with self._lock:
            self._cache = result
            self._cached_at = time.monotonic()
        return dict(result)

    def _collect(self, force: bool) -> dict[str, Any]:
        internet = self._internet_status()
        system = self._settings.get().system
        manifest_url = (system.update_manifest_url or "").strip()
        result: dict[str, Any] = {
            "internet": internet,
            "current_version": __version__,
            "configured": bool(manifest_url),
            "enabled": bool(system.update_check_enabled),
            "manifest_url": manifest_url,
            "latest_version": "",
            "download_url": "",
            "notes": "",
            "published_at": "",
            "sha256": "",
            "update_available": False,
            "checked_at": iso_utc(utcnow()),
            "error": "",
        }
        if not manifest_url:
            result["error"] = "No release manifest URL is configured."
            return result
        if not system.update_check_enabled and not force:
            result["error"] = "Automatic update checks are disabled."
            return result
        parsed = urlparse(manifest_url)
        if parsed.scheme.lower() not in {"http", "https"}:
            result["error"] = "The release manifest URL must start with http:// or https://."
            return result
        if not internet.get("online"):
            result["error"] = "The server is offline, so the release manifest could not be checked."
            return result

        try:
            response = httpx.get(
                manifest_url,
                timeout=self._timeout,
                follow_redirects=True,
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
            )
            response.raise_for_status()
            payload = response.json()
            manifest = normalize_manifest(payload)
        except Exception as exc:
            LOG.warning("Update check failed: %s", exc)
            result["error"] = f"Could not read the release manifest: {exc}"
            return result

        result.update(manifest)
        result["update_available"] = update_available(
            result["latest_version"], result["current_version"]
        )
        return result

    def _internet_status(self) -> dict[str, Any]:
        last_error = ""
        for target in _INTERNET_TARGETS:
            started = time.monotonic()
            try:
                response = httpx.get(
                    target,
                    timeout=self._timeout,
                    follow_redirects=True,
                    headers={"User-Agent": _USER_AGENT},
                )
                if response.status_code < 500:
                    return {
                        "online": True,
                        "latency_ms": round((time.monotonic() - started) * 1000, 1),
                        "checked_at": iso_utc(utcnow()),
                        "error": "",
                    }
                last_error = f"HTTP {response.status_code}"
            except Exception as exc:
                last_error = str(exc)
        return {
            "online": False,
            "latency_ms": None,
            "checked_at": iso_utc(utcnow()),
            "error": last_error or "No internet connection",
        }

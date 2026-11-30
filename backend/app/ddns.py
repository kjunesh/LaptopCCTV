"""Dynamic DNS updater for DuckDNS, No-IP and custom HTTP services."""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Optional
from urllib.parse import urlparse

import httpx

from .settings_store import DdnsSettings, SettingsStore
from .system import SystemMonitor

LOG = logging.getLogger("laptopcctv.ddns")


class DdnsService:
    def __init__(self, settings: SettingsStore, system: SystemMonitor) -> None:
        self.settings = settings
        self.system = system
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_ip = ""
        self._last_at = ""
        self._last_error = ""
        self._last_checked = ""
        self._running = False
        self._updates = 0

    # ------------------------------------------------------------------ control
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="ddns", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=8)
        self._thread = None

    def reconfigure(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        if self._stop.wait(10):
            return
        while not self._stop.is_set():
            cfg = self.settings.get().ddns
            if cfg.enabled:
                try:
                    self.update_now(force=False)
                except Exception:
                    LOG.exception("DDNS update failed unexpectedly")
                wait = max(60, cfg.interval_minutes * 60)
            else:
                wait = 60
            self._wake.wait(timeout=wait)
            self._wake.clear()
        self._running = False

    # ------------------------------------------------------------------- update
    def update_now(self, force: bool = True) -> tuple[bool, str]:
        cfg = self.settings.get().ddns
        if not cfg.enabled:
            return False, "Dynamic DNS is disabled"
        with self._lock:
            self._running = True
        try:
            ip = self.system.refresh_public_ip(force=force)
            if not ip:
                raise RuntimeError(self.system.public_ip_info().get("error") or "Public IP is unavailable")
            with self._lock:
                self._last_checked = datetime.now().isoformat(timespec="seconds")
                unchanged = bool(self._last_ip and self._last_ip == ip)
            if unchanged and not force:
                with self._lock:
                    self._last_error = ""
                return True, f"Public IP unchanged ({ip})"
            ok, detail = self._call_provider(cfg, ip)
            with self._lock:
                self._last_checked = datetime.now().isoformat(timespec="seconds")
                if ok:
                    self._last_ip = ip
                    self._last_at = datetime.now().isoformat(timespec="seconds")
                    self._last_error = ""
                    self._updates += 1
                else:
                    self._last_error = detail[:400]
            if ok:
                LOG.info("DDNS updated %s to %s", cfg.domain or cfg.provider, ip)
            else:
                LOG.warning("DDNS update failed for %s: %s", cfg.domain or cfg.provider, detail)
            return ok, detail
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            with self._lock:
                self._last_error = detail[:400]
                self._last_checked = datetime.now().isoformat(timespec="seconds")
            LOG.warning("DDNS update error: %s", detail)
            return False, detail
        finally:
            with self._lock:
                self._running = False

    def _call_provider(self, cfg: DdnsSettings, ip: str) -> tuple[bool, str]:
        headers = {"User-Agent": "LycandroneServer/1.0"}
        with httpx.Client(timeout=15.0, follow_redirects=False, headers=headers) as client:
            if cfg.provider == "duckdns":
                subdomain = cfg.domain.strip().lower()
                if subdomain.endswith(".duckdns.org"):
                    subdomain = subdomain[: -len(".duckdns.org")]
                params = {"domains": subdomain, "token": cfg.token.strip(), "ip": ip}
                response = client.get("https://www.duckdns.org/update", params=params)
                text = response.text.strip()
                if response.status_code == 200 and text.upper() == "OK":
                    return True, f"DuckDNS updated {subdomain}.duckdns.org to {ip}"
                return False, f"DuckDNS returned HTTP {response.status_code}: {text[:120]}"

            if cfg.provider == "noip":
                auth = httpx.BasicAuth(cfg.username.strip(), cfg.password) if cfg.username else None
                params = {"hostname": cfg.domain.strip(), "myip": ip}
                response = client.get(
                    "https://dynupdate.no-ip.com/nic/update", params=params, auth=auth
                )
                text = response.text.strip().lower()
                if response.status_code == 200 and (text.startswith("good") or text.startswith("nochg")):
                    return True, f"No-IP updated {cfg.domain} to {ip} ({text})"
                return False, f"No-IP returned HTTP {response.status_code}: {text[:120]}"

            if cfg.provider == "custom":
                url = cfg.custom_url.replace("{ip}", ip).replace("{domain}", cfg.domain)
                parsed = urlparse(url)
                if parsed.scheme not in {"http", "https"}:
                    return False, "Custom DDNS URL must use http or https"
                auth = httpx.BasicAuth(cfg.username, cfg.password) if cfg.username else None
                response = client.get(url, auth=auth)
                if 200 <= response.status_code < 400:
                    return True, f"Custom DDNS endpoint returned HTTP {response.status_code}"
                return False, f"Custom DDNS endpoint returned HTTP {response.status_code}"
        return False, "Unknown DDNS provider"

    # ------------------------------------------------------------------- status
    def status(self) -> dict:
        cfg = self.settings.get().ddns
        with self._lock:
            return {
                "enabled": cfg.enabled,
                "provider": cfg.provider,
                "domain": cfg.domain,
                "interval_minutes": cfg.interval_minutes,
                "running": bool(self._thread and self._thread.is_alive()),
                "updating": self._running,
                "last_ip": self._last_ip,
                "last_update_at": self._last_at,
                "last_checked_at": self._last_checked,
                "last_error": self._last_error,
                "updates": self._updates,
                "public_ip": self.system.public_ip_info(),
            }

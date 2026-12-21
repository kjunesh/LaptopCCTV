"""Motion alerts via WhatsApp webhook, Telegram and email, with optional snapshots."""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import logging
import smtplib
import socket
import ssl
import threading
import time
from datetime import datetime
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from typing import Optional

import httpx

from .config import AppPaths, StartupConfig, public_base_url
from .database import Database
from .models import MotionEvent
from .settings_store import AlertSettings, SettingsStore

LOG = logging.getLogger("laptopcctv.alerts")


def _smtp_is_transient(exc: Exception) -> bool:
    """Return True for errors worth retrying once (network/4xx temporary)."""

    if isinstance(exc, (TimeoutError, socket.timeout, ConnectionError, smtplib.SMTPServerDisconnected)):
        return True
    if isinstance(exc, smtplib.SMTPResponseException):
        return 400 <= exc.smtp_code < 500
    return False


def _smtp_error_detail(exc: Exception, alerts: AlertSettings) -> str:
    """Turn a raw SMTP exception into an actionable message for the UI/logs."""

    raw = str(exc).strip()[:200]
    name = type(exc).__name__
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        if alerts.smtp_provider == "gmail" or "gmail" in alerts.smtp_host.lower():
            hint = "Gmail requires a 16-character app password, not your account password."
        elif alerts.smtp_provider == "outlook" or "office365" in alerts.smtp_host.lower():
            hint = "Microsoft 365 retired SMTP basic auth; use OAuth2 or a different provider."
        else:
            hint = "Check the SMTP username and password (many providers require an app password)."
        return f"Authentication failed: {raw}. {hint}"
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return f"All recipients were rejected: {raw}"
    if isinstance(exc, smtplib.SMTPConnectError):
        return f"Could not connect to {alerts.smtp_host}:{alerts.smtp_port}: {raw}"
    if isinstance(exc, (TimeoutError, socket.timeout, ConnectionError, smtplib.SMTPServerDisconnected)):
        detail = f"Connection to the SMTP server failed or timed out: {raw}"
        if alerts.smtp_provider == "gmail" or "gmail" in alerts.smtp_host.lower():
            detail += " A wrong password can close the connection; Gmail requires a 16-character app password."
        return detail
    if isinstance(exc, smtplib.SMTPDataError):
        return f"The mail server rejected the message: {raw}"
    return f"{name}: {raw}"


class AlertService:
    def __init__(
        self,
        db: Database,
        paths: AppPaths,
        startup: StartupConfig,
        settings: SettingsStore,
    ) -> None:
        self.db = db
        self.paths = paths
        self.startup = startup
        self.settings = settings
        self._lock = threading.Lock()
        self._last_alert = 0.0
        self._last_error = ""
        self._sent = 0
        self._failed = 0
        self._last_sent_at = ""
        self._pending: set[threading.Thread] = set()

    # ------------------------------------------------------------------ public
    def handle_motion(self, payload: dict) -> None:
        """Called from the recorder thread; dispatch without blocking capture."""

        alerts = self.settings.get().alerts
        if not (
            alerts.telegram_enabled
            or alerts.email_enabled
            or alerts.whatsapp_enabled
        ):
            LOG.debug("Motion event %s has alerts disabled", payload.get("event_id"))
            return
        now = time.monotonic()
        # Critical guard alerts (e.g. GuardVision dog-safety incidents) must
        # not be suppressed by the routine-alert cooldown.
        critical = str(payload.get("priority") or "").strip().lower() == "critical"
        with self._lock:
            if (
                not critical
                and self._last_alert
                and now - self._last_alert < alerts.cooldown_seconds
            ):
                LOG.info(
                    "Motion alert suppressed by cooldown (%ss remaining)",
                    int(alerts.cooldown_seconds - (now - self._last_alert)),
                )
                return
            self._last_alert = now
        thread = threading.Thread(
            target=self._deliver,
            args=(dict(payload), alerts.model_copy(deep=True)),
            name="motion-alert",
            daemon=True,
        )
        thread.start()
        self._track(thread)

    def _track(self, thread: threading.Thread) -> None:
        with self._lock:
            self._pending.add(thread)

    def wait(self, timeout: float = 20.0) -> None:
        deadline = time.monotonic() + timeout
        while True:
            with self._lock:
                pending = list(self._pending)
            if not pending:
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            pending[0].join(timeout=min(remaining, 1.0))
            with self._lock:
                self._pending = {t for t in self._pending if t.is_alive()}

    # ---------------------------------------------------------------- delivery
    def _deliver(self, payload: dict, alerts: AlertSettings) -> None:
        message = self._message(payload)
        event_id = payload.get("event_id")
        snapshot = self._inline_snapshot(payload.get("snapshot_base64")) or self._resolve_snapshot(
            payload.get("snapshot_path")
        )
        successes: list[str] = []
        failures: list[str] = []

        if alerts.telegram_enabled:
            ok, detail = self._send_telegram(alerts, message, snapshot if alerts.attach_snapshot else None)
            (successes if ok else failures).append(f"telegram: {detail}")

        if alerts.email_enabled:
            ok, detail = self._send_email(alerts, message, snapshot if alerts.attach_snapshot else None)
            (successes if ok else failures).append(f"email: {detail}")

        if alerts.whatsapp_enabled:
            ok, detail = self._send_whatsapp_webhook(alerts, payload, message, snapshot)
            (successes if ok else failures).append(f"whatsapp: {detail}")

        with self._lock:
            if successes:
                self._sent += 1
                self._last_sent_at = datetime.now().isoformat(timespec="seconds")
            if failures:
                self._failed += 1
                self._last_error = "; ".join(failures)[:500]

        if successes and event_id:
            try:
                with self.db.session() as db:
                    event = db.get(MotionEvent, int(event_id))
                    if event is not None:
                        event.alert_sent = True
            except Exception:
                LOG.exception("Could not mark motion event %s as alerted", event_id)
        if successes:
            LOG.info("Motion alert sent for event %s via %s", event_id, ", ".join(successes))
        if failures:
            LOG.warning("Motion alert failures for event %s: %s", event_id, "; ".join(failures))

    def _message(self, payload: dict) -> str:
        custom = str(payload.get("message") or "").strip()
        if custom:
            link = f"{public_base_url(self.startup)}/guard"
            return f"{custom}\nGuard dashboard: {link}"
        camera = payload.get("camera_name") or "Camera"
        occurred = payload.get("occurred_at") or datetime.now().isoformat(timespec="seconds")
        area = payload.get("area_percent")
        link = f"{public_base_url(self.startup)}/events"
        lines = [
            "Motion detected",
            f"Camera: {camera}",
            f"Time: {occurred}",
        ]
        if area is not None:
            lines.append(f"Motion area: {area}%")
        lines.append(f"Dashboard: {link}")
        return "\n".join(lines)

    def _inline_snapshot(self, encoded: object) -> Optional[Path]:
        """Save a base64 screenshot sent by the guard and return its path."""

        if not isinstance(encoded, str) or not encoded.strip():
            return None
        try:
            raw = base64.b64decode(encoded, validate=True)
        except ValueError:
            LOG.warning("Ignoring guard alert screenshot that is not valid base64")
            return None
        if len(raw) < 100 or not (raw[:2] == b"\xff\xd8" or raw[:8] == b"\x89PNG\r\n\x1a\n"):
            LOG.warning("Ignoring guard alert screenshot that is not a JPEG/PNG image")
            return None
        try:
            folder = self.paths.data_dir / "guard-alerts"
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"alert-{datetime.now().strftime('%Y%m%d%H%M%S')}.jpg"
            path.write_bytes(raw)
            return path
        except OSError:
            LOG.warning("Could not save guard alert screenshot", exc_info=True)
            return None

    def _resolve_snapshot(self, relative: Optional[str]) -> Optional[Path]:
        if not relative:
            return None
        candidate = (self.paths.data_dir / relative).resolve()
        try:
            candidate.relative_to(self.paths.data_dir.resolve())
        except ValueError:
            LOG.warning("Refusing to attach snapshot outside the data dir")
            return None
        return candidate if candidate.is_file() else None

    # ---------------------------------------------------------------- telegram
    def _send_telegram(
        self, alerts: AlertSettings, message: str, snapshot: Optional[Path]
    ) -> tuple[bool, str]:
        token = alerts.telegram_token.strip()
        chat_id = alerts.telegram_chat_id.strip()
        if not token or not chat_id:
            return False, "bot token or chat ID is missing"
        base = f"https://api.telegram.org/bot{token}"
        try:
            with httpx.Client(timeout=20.0) as client:
                if snapshot is not None:
                    with snapshot.open("rb") as handle:
                        response = client.post(
                            f"{base}/sendPhoto",
                            data={
                                "chat_id": chat_id,
                                "caption": message[:1024],
                                "disable_notification": "false",
                            },
                            files={"photo": (snapshot.name, handle, "image/jpeg")},
                        )
                    if response.status_code == 200 and response.json().get("ok"):
                        return True, "photo sent"
                    # Retry as text if Telegram rejects the image.
                response = client.post(
                    f"{base}/sendMessage",
                    data={"chat_id": chat_id, "text": message[:4000], "disable_web_page_preview": "true"},
                )
            if response.status_code == 200 and response.json().get("ok"):
                return True, "message sent"
            detail = ""
            try:
                detail = response.json().get("description", "")
            except Exception:
                detail = response.text[:200]
            return False, f"Telegram rejected the request ({response.status_code}): {detail}"
        except Exception as exc:
            return False, f"{type(exc).__name__}: {exc}"

    # ------------------------------------------------------- whatsapp webhook
    def _send_whatsapp_webhook(
        self,
        alerts: AlertSettings,
        payload: dict,
        message: str,
        snapshot: Optional[Path],
        event_type: str = "motion",
    ) -> tuple[bool, str]:
        """POST a self-contained event to a webhook that forwards to WhatsApp."""

        url = alerts.whatsapp_webhook_url.strip()
        if not url:
            return False, "webhook URL is missing"
        body: dict = {
            "type": event_type,
            "event_id": payload.get("event_id"),
            "camera": payload.get("camera_name") or "Camera",
            "camera_id": payload.get("camera_id"),
            "occurred_at": payload.get("occurred_at") or datetime.now().isoformat(timespec="seconds"),
            "area_percent": payload.get("area_percent"),
            "message": message,
            "dashboard": f"{public_base_url(self.startup)}/events",
        }
        if snapshot is not None and alerts.attach_snapshot:
            try:
                body["snapshot"] = {
                    "filename": snapshot.name,
                    "content_type": "image/jpeg",
                    "base64": base64.b64encode(snapshot.read_bytes()).decode("ascii"),
                }
            except OSError as exc:
                LOG.warning("Could not attach snapshot to WhatsApp webhook: %s", exc)
        raw = json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        secret = alerts.whatsapp_webhook_secret.strip()
        if secret:
            signature = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
            headers["X-Lycandrone-Signature"] = f"sha256={signature}"
        try:
            with httpx.Client(timeout=20.0) as client:
                response = client.post(url, content=raw, headers=headers)
            if 200 <= response.status_code < 300:
                return True, f"webhook delivered ({response.status_code})"
            detail = f"Webhook rejected the request ({response.status_code}): {response.text[:200]}"
            transient = response.status_code in {408, 425, 429, 500, 502, 503, 504}
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            transient = True
        if not transient:
            return False, detail
        # One retry covers the WhatsApp bridge's brief reconnect windows and
        # other transient network hiccups without duplicating a real message.
        LOG.info("Transient WhatsApp webhook error, retrying once: %s", detail)
        time.sleep(2)
        try:
            with httpx.Client(timeout=20.0) as client:
                response = client.post(url, content=raw, headers=headers)
            if 200 <= response.status_code < 300:
                return True, f"webhook delivered ({response.status_code}) after retry"
            return False, f"Webhook rejected the request ({response.status_code}): {response.text[:200]}"
        except Exception as exc:
            return False, f"{type(exc).__name__}: {exc}"

    # ------------------------------------------------------------------- email
    def _send_email(
        self, alerts: AlertSettings, message: str, snapshot: Optional[Path]
    ) -> tuple[bool, str]:
        recipients = [item.strip() for item in alerts.smtp_to.split(",") if item.strip()]
        sender = alerts.smtp_from or alerts.smtp_user
        if not (alerts.smtp_host and recipients and sender):
            return False, "SMTP host, sender or recipients are missing"
        if alerts.smtp_user and not alerts.smtp_password:
            return (
                False,
                "SMTP password is missing. Add an app password for Gmail/Yahoo, "
                "or clear the SMTP username to send without authentication.",
            )
        email = EmailMessage()
        email["Subject"] = "Lycandrone: motion detected"
        email["From"] = sender
        email["To"] = ", ".join(recipients)
        email["Date"] = formatdate(localtime=True)
        email["Message-ID"] = make_msgid(domain=(alerts.smtp_host or "localhost").split("@")[-1])
        email["X-Mailer"] = "Lycandrone Server"
        email.set_content(message)
        html_body = f"<p>{html.escape(message).replace(chr(10), '<br>')}</p>"
        if snapshot is not None:
            html_body += '<p><img src="cid:motion-snapshot" alt="Motion snapshot" style="max-width:640px"></p>'
        email.add_alternative(html_body, subtype="html")
        if snapshot is not None:
            try:
                data = snapshot.read_bytes()
                parts = email.get_payload()
                if isinstance(parts, list) and len(parts) > 1 and isinstance(parts[1], EmailMessage):
                    parts[1].add_related(
                        data,
                        maintype="image",
                        subtype="jpeg",
                        cid="<motion-snapshot>",
                        filename=snapshot.name,
                    )
            except OSError as exc:
                LOG.warning("Could not read motion snapshot for email: %s", exc)

        context = ssl.create_default_context()
        for attempt in range(2):
            try:
                if alerts.smtp_security == "ssl":
                    server: smtplib.SMTP = smtplib.SMTP_SSL(
                        alerts.smtp_host, alerts.smtp_port, timeout=25, context=context
                    )
                else:
                    server = smtplib.SMTP(alerts.smtp_host, alerts.smtp_port, timeout=25)
                with server:
                    server.ehlo()
                    if alerts.smtp_security == "starttls":
                        server.starttls(context=context)
                        server.ehlo()
                    if alerts.smtp_user:
                        server.login(alerts.smtp_user, alerts.smtp_password)
                    server.send_message(email)
                return True, f"sent to {len(recipients)} recipient(s)"
            except Exception as exc:
                if _smtp_is_transient(exc) and attempt == 0:
                    LOG.info("Transient SMTP error, retrying once: %s", exc)
                    time.sleep(2)
                    continue
                return False, _smtp_error_detail(exc, alerts)
        return False, "Could not send email after retry"

    # -------------------------------------------------------------------- tests
    def send_test(self, channel: str) -> tuple[bool, str]:
        alerts = self.settings.get().alerts
        message = (
            "Lycandrone test alert\n"
            f"Sent {datetime.now().isoformat(timespec='seconds')}\n"
            f"Dashboard: {public_base_url(self.startup)}/"
        )
        if channel == "telegram":
            if not alerts.telegram_token or not alerts.telegram_chat_id:
                return False, "Telegram is not configured"
            return self._send_telegram(alerts, message, None)
        if channel == "email":
            if not (alerts.smtp_host and alerts.smtp_to and (alerts.smtp_from or alerts.smtp_user)):
                return False, "Email is not configured"
            return self._send_email(alerts, message, None)
        if channel == "whatsapp":
            if not alerts.whatsapp_webhook_url:
                return False, "WhatsApp webhook is not configured"
            test_payload = {
                "type": "test",
                "event_id": None,
                "camera_name": "Test camera",
                "occurred_at": datetime.now().isoformat(timespec="seconds"),
                "area_percent": None,
            }
            return self._send_whatsapp_webhook(alerts, test_payload, message, None, event_type="test")
        return False, "channel must be 'telegram', 'email' or 'whatsapp'"

    def status(self) -> dict:
        alerts = self.settings.get().alerts
        with self._lock:
            return {
                "telegram_enabled": alerts.telegram_enabled,
                "email_enabled": alerts.email_enabled,
                "whatsapp_enabled": alerts.whatsapp_enabled,
                "cooldown_seconds": alerts.cooldown_seconds,
                "sent": self._sent,
                "failed": self._failed,
                "last_sent_at": self._last_sent_at,
                "last_error": self._last_error,
                "in_flight": sum(1 for t in self._pending if t.is_alive()),
            }

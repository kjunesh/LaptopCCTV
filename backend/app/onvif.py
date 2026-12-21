"""Minimal ONVIF client: WS-Discovery plus SOAP media profiles and stream URIs.

The client is deliberately dependency-light: WS-Discovery uses the
``wsdiscovery`` package that is already part of the runtime, and the SOAP calls
use ``requests`` with the standard library XML parser. No WSDL download and no
``zeep``/``suds`` stack is needed.

Flow for adding an IP camera:

1. ``OnvifDiscovery().discover()`` finds devices on the LAN (UDP 3702).
2. ``probe(xaddr, username, password)`` reads the device information and the
   media profiles, resolving each profile to an RTSP URI.
3. The URI (with credentials embedded) is stored as the camera ``source``.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import quote, urlparse, urlunparse
from xml.sax.saxutils import escape

import requests

LOG = logging.getLogger("laptopcctv.onvif")

SOAP_NS = "http://www.w3.org/2003/05/soap-envelope"
DEVICE_NS = "http://www.onvif.org/ver10/device/wsdl"
MEDIA_NS = "http://www.onvif.org/ver10/media/wsdl"
SCHEMA_NS = "http://www.onvif.org/ver10/schema"
WSSE_NS = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
WSU_NS = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"
PASSWORD_DIGEST = (
    "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest"
)
BASE64_BINARY = (
    "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary"
)

DEFAULT_TIMEOUT = 6.0


def wsdiscovery_available() -> bool:
    try:
        import wsdiscovery  # noqa: F401
    except ImportError:
        return False
    return True


@dataclass
class OnvifDevice:
    """A device found on the network or probed directly."""

    address: str
    port: int = 80
    name: str = ""
    manufacturer: str = ""
    model: str = ""
    firmware: str = ""
    serial: str = ""
    profiles: list[dict] = field(default_factory=list)
    ptz_support: bool = False
    xaddr: str = ""
    scheme: str = "http"

    def to_dict(self) -> dict[str, Any]:
        # Credentials are never part of the device object.
        return {
            "address": self.address,
            "port": self.port,
            "name": self.name,
            "manufacturer": self.manufacturer,
            "model": self.model,
            "firmware": self.firmware,
            "serial": self.serial,
            "profiles": self.profiles,
            "ptz_support": self.ptz_support,
            "xaddr": self.xaddr,
            "scheme": self.scheme,
        }


def _security_header(username: str, password: str) -> str:
    """WS-Security UsernameToken with a password digest."""

    if not username:
        return ""
    nonce = os.urandom(16)
    created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    digest = base64.b64encode(
        hashlib.sha1(nonce + created.encode("utf-8") + password.encode("utf-8")).digest()
    ).decode("ascii")
    return (
        "<s:Header>"
        f'<wsse:Security xmlns:wsse="{WSSE_NS}" xmlns:wsu="{WSU_NS}" mustUnderstand="true">'
        "<wsse:UsernameToken>"
        f"<wsse:Username>{escape(username)}</wsse:Username>"
        f'<wsse:Password Type="{PASSWORD_DIGEST}">{digest}</wsse:Password>'
        f'<wsse:Nonce EncodingType="{BASE64_BINARY}">{base64.b64encode(nonce).decode("ascii")}</wsse:Nonce>'
        f"<wsu:Created>{created}</wsu:Created>"
        "</wsse:UsernameToken>"
        "</wsse:Security>"
        "</s:Header>"
    )


def _soap_envelope(body: str, username: str = "", password: str = "") -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<s:Envelope xmlns:s="{SOAP_NS}">'
        f"{_security_header(username, password)}"
        f"<s:Body>{body}</s:Body>"
        "</s:Envelope>"
    ).encode("utf-8")


def _fault_text(root: ET.Element) -> str:
    fault = root.find(f".//{{{SOAP_NS}}}Fault")
    if fault is None:
        return ""
    reason = fault.find(f"{{{SOAP_NS}}}Reason")
    if reason is not None:
        return " ".join(text.strip() for text in reason.itertext() if text.strip())
    return " ".join(text.strip() for text in fault.itertext() if text.strip())


def _call(
    xaddr: str,
    body: str,
    username: str = "",
    password: str = "",
    *,
    timeout: float = DEFAULT_TIMEOUT,
    insecure: bool = False,
    session: Optional[requests.Session] = None,
) -> ET.Element:
    """POST one SOAP request, trying WS-Security, HTTP digest and basic auth."""

    if not xaddr:
        raise ValueError("ONVIF service address is required")
    url = xaddr
    if not urlparse(url).scheme:
        url = "http://" + url
    requester = session or requests
    attempts: list[dict[str, Any]] = [{"data": _soap_envelope(body, username, password)}]
    if username:
        # Some cameras only implement HTTP authentication for the media service.
        attempts.append({"data": _soap_envelope(body), "auth": requests.auth.HTTPDigestAuth(username, password)})
        attempts.append({"data": _soap_envelope(body), "auth": requests.auth.HTTPBasicAuth(username, password)})

    response = None
    last_error: Optional[Exception] = None
    for attempt in attempts:
        try:
            response = requester.post(
                url,
                headers={"Content-Type": f'application/soap+xml; charset=utf-8'},
                timeout=timeout,
                verify=not insecure,
                **attempt,
            )
        except requests.RequestException as exc:
            last_error = exc
            continue
        if response.status_code not in (401, 403):
            break
        last_error = RuntimeError(f"ONVIF authentication failed ({response.status_code})")
    if response is None:
        raise RuntimeError(f"Could not reach the ONVIF camera: {last_error}")
    if response.status_code >= 400:
        raise RuntimeError(f"ONVIF request failed ({response.status_code}): {response.text[:200]}")
    try:
        root = ET.fromstring(response.content)
    except ET.ParseError as exc:
        raise RuntimeError(f"ONVIF returned invalid XML: {exc}") from exc
    fault = _fault_text(root)
    if fault:
        raise RuntimeError(f"ONVIF fault: {fault}")
    return root


def normalize_xaddr(xaddr: str = "", host: str = "", port: int = 0, scheme: str = "http") -> str:
    """Build a device service URL from a discovery result or manual input."""

    if xaddr:
        url = xaddr.strip()
        if not urlparse(url).scheme:
            url = f"{scheme or 'http'}://{url}"
        parsed = urlparse(url)
        if not parsed.path or parsed.path == "/":
            url = urlunparse(parsed._replace(path="/onvif/device_service"))
        return url
    host = (host or "").strip()
    if not host:
        raise ValueError("An ONVIF address or host is required")
    if host.startswith(("http://", "https://")):
        return normalize_xaddr(host)
    scheme = (scheme or "http").lower()
    default_port = 443 if scheme == "https" else 80
    port_value = int(port or default_port)
    if port_value == default_port:
        return f"{scheme}://{host}/onvif/device_service"
    return f"{scheme}://{host}:{port_value}/onvif/device_service"


def get_device_information(
    xaddr: str,
    username: str = "",
    password: str = "",
    *,
    timeout: float = DEFAULT_TIMEOUT,
    insecure: bool = False,
) -> dict[str, str]:
    root = _call(
        xaddr,
        f'<tds:GetDeviceInformation xmlns:tds="{DEVICE_NS}"/>',
        username,
        password,
        timeout=timeout,
        insecure=insecure,
    )
    node = root.find(f".//{{{DEVICE_NS}}}GetDeviceInformationResponse")
    if node is None:
        node = root.find(".//GetDeviceInformationResponse")
    if node is None:
        return {}

    def text(tag: str) -> str:
        value = node.findtext(f"{{{DEVICE_NS}}}{tag}")
        if value is None:
            value = node.findtext(tag)
        return value or ""

    return {
        "manufacturer": text("Manufacturer"),
        "model": text("Model"),
        "firmware": text("FirmwareVersion"),
        "serial": text("SerialNumber"),
        "hardware": text("HardwareId"),
    }


def get_profiles(
    xaddr: str,
    username: str = "",
    password: str = "",
    *,
    timeout: float = DEFAULT_TIMEOUT,
    insecure: bool = False,
) -> list[dict[str, Any]]:
    """Return media profiles that carry a video encoder configuration."""

    root = _call(
        xaddr,
        f'<trt:GetProfiles xmlns:trt="{MEDIA_NS}"/>',
        username,
        password,
        timeout=timeout,
        insecure=insecure,
    )
    profiles: list[dict[str, Any]] = []
    for node in root.findall(f".//{{{MEDIA_NS}}}Profiles"):
        encoder = node.find(f"{{{SCHEMA_NS}}}VideoEncoderConfiguration")
        if encoder is None:
            # Audio/metadata-only profiles cannot be used as a video source.
            continue
        resolution = encoder.find(f"{{{SCHEMA_NS}}}Resolution")
        rate = encoder.find(f"{{{SCHEMA_NS}}}RateControl")
        width = int(resolution.findtext(f"{{{SCHEMA_NS}}}Width") or 0) if resolution is not None else 0
        height = int(resolution.findtext(f"{{{SCHEMA_NS}}}Height") or 0) if resolution is not None else 0
        fps = 0
        if rate is not None:
            try:
                fps = int(float(rate.findtext(f"{{{SCHEMA_NS}}}FrameRateLimit") or 0))
            except ValueError:
                fps = 0
        token = node.get("token") or ""
        profiles.append(
            {
                "token": token,
                "name": node.findtext(f"{{{SCHEMA_NS}}}Name") or token,
                "encoding": encoder.findtext(f"{{{SCHEMA_NS}}}Encoding") or "",
                "width": width,
                "height": height,
                "fps": fps,
            }
        )
    return profiles


def get_stream_uri(
    xaddr: str,
    profile_token: str,
    username: str = "",
    password: str = "",
    *,
    timeout: float = DEFAULT_TIMEOUT,
    insecure: bool = False,
) -> str:
    body = (
        f'<trt:GetStreamUri xmlns:trt="{MEDIA_NS}">'
        "<trt:StreamSetup>"
        f'<tt:Stream xmlns:tt="{SCHEMA_NS}">RTP-Unicast</tt:Stream>'
        f"<tt:Transport><tt:Protocol>RTSP</tt:Protocol></tt:Transport>"
        "</trt:StreamSetup>"
        f"<trt:ProfileToken>{escape(profile_token)}</trt:ProfileToken>"
        "</trt:GetStreamUri>"
    )
    root = _call(xaddr, body, username, password, timeout=timeout, insecure=insecure)
    return root.findtext(f".//{{{SCHEMA_NS}}}Uri") or ""


def with_credentials(uri: str, username: str, password: str) -> str:
    """Embed credentials in an RTSP URI when the camera did not include them."""

    if not uri or not username:
        return uri
    parsed = urlparse(uri)
    if parsed.scheme not in {"rtsp", "rtsps", "http", "https"}:
        return uri
    if parsed.username:
        return uri
    host = parsed.hostname or ""
    if not host:
        return uri
    netloc = f"{quote(username, safe='')}:{quote(password, safe='')}@{host}"
    if parsed.port:
        netloc += f":{parsed.port}"
    return urlunparse(parsed._replace(netloc=netloc))


def probe(
    xaddr: str = "",
    username: str = "",
    password: str = "",
    *,
    host: str = "",
    port: int = 0,
    scheme: str = "http",
    timeout: float = DEFAULT_TIMEOUT,
    insecure: bool = False,
    include_streams: bool = True,
) -> OnvifDevice:
    """Read device information and profiles, resolving each profile's RTSP URI."""

    service = normalize_xaddr(xaddr, host, port, scheme)
    info = get_device_information(service, username, password, timeout=timeout, insecure=insecure)
    profiles = get_profiles(service, username, password, timeout=timeout, insecure=insecure)
    if include_streams:
        for profile in profiles:
            try:
                uri = get_stream_uri(
                    service, profile["token"], username, password,
                    timeout=timeout, insecure=insecure,
                )
                profile["stream_uri"] = with_credentials(uri, username, password)
            except RuntimeError as exc:
                LOG.debug("Could not resolve stream URI for %s: %s", profile["token"], exc)
                profile["stream_uri"] = ""
    parsed = urlparse(service)
    return OnvifDevice(
        address=parsed.hostname or host,
        port=parsed.port or (443 if parsed.scheme == "https" else 80),
        name=info.get("model") or f"ONVIF Camera {parsed.hostname or host}",
        manufacturer=info.get("manufacturer", ""),
        model=info.get("model", ""),
        firmware=info.get("firmware", ""),
        serial=info.get("serial", ""),
        profiles=profiles,
        xaddr=service,
        scheme=parsed.scheme or scheme,
    )


def resolve_stream_uri(onvif_config: dict[str, Any]) -> str:
    """Resolve a stored ONVIF camera config to a concrete RTSP URI."""

    config = dict(onvif_config or {})
    token = str(config.get("profile_token") or "")
    service = normalize_xaddr(
        str(config.get("xaddr") or ""),
        str(config.get("host") or ""),
        int(config.get("port") or 0),
        str(config.get("scheme") or "http"),
    )
    username = str(config.get("username") or "")
    password = str(config.get("password") or "")
    if not token:
        profiles = get_profiles(service, username, password)
        if not profiles:
            raise RuntimeError("The ONVIF camera reported no usable video profiles")
        token = profiles[0]["token"]
    uri = get_stream_uri(service, token, username, password)
    return with_credentials(uri, username, password)


class OnvifDiscovery:
    """ONVIF device discovery over WS-Discovery (UDP 3702)."""

    def __init__(self, timeout: float = 5.0) -> None:
        self._timeout = timeout

    def discover(
        self,
        username: str = "",
        password: str = "",
        *,
        probe_devices: bool = False,
        insecure: bool = False,
    ) -> list[OnvifDevice]:
        if not wsdiscovery_available():
            LOG.warning("ONVIF discovery unavailable: wsdiscovery is not installed")
            return []

        from wsdiscovery import QName
        from wsdiscovery.discovery import ThreadedWSDiscovery

        wsd = ThreadedWSDiscovery()
        wsd.start()
        try:
            services = wsd.searchServices(
                types=[QName(DEVICE_NS, "Device")],
                timeout=self._timeout,
            )
            xaddrs: list[str] = []
            for service in services:
                for xaddr in service.getXAddrs() or []:
                    if xaddr not in xaddrs:
                        xaddrs.append(xaddr)
        finally:
            wsd.stop()

        devices: list[OnvifDevice] = []
        seen: set[str] = set()
        for xaddr in xaddrs:
            parsed = urlparse(xaddr)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                continue
            key = f"{parsed.scheme}://{parsed.hostname}:{parsed.port or ''}"
            if key in seen:
                continue
            seen.add(key)
            device = OnvifDevice(
                address=parsed.hostname,
                port=parsed.port or (443 if parsed.scheme == "https" else 80),
                xaddr=xaddr,
                scheme=parsed.scheme,
            )
            if probe_devices:
                try:
                    probed = probe(
                        xaddr,
                        username,
                        password,
                        timeout=self._timeout,
                        insecure=insecure,
                        include_streams=False,
                    )
                    device.name = probed.name
                    device.manufacturer = probed.manufacturer
                    device.model = probed.model
                    device.firmware = probed.firmware
                    device.serial = probed.serial
                    device.profiles = probed.profiles
                except Exception as exc:  # noqa: BLE001 - one bad device must not stop discovery
                    LOG.debug("Could not query ONVIF device %s: %s", xaddr, exc)
            devices.append(device)
        return devices

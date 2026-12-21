"""Tests for the dependency-free ONVIF client and its dashboard endpoints."""

from __future__ import annotations

import sys
import types
import xml.etree.ElementTree as ET

import pytest

from app import onvif
from app.onvif import (
    OnvifDevice,
    OnvifDiscovery,
    _security_header,
    get_device_information,
    get_profiles,
    get_stream_uri,
    normalize_xaddr,
    probe,
    resolve_stream_uri,
    with_credentials,
)
from app.settings_store import CameraV3Settings, RuntimeSettings

PROFILES_XML = """<?xml version="1.0" encoding="UTF-8"?>
<SOAP-ENV:Envelope xmlns:SOAP-ENV="http://www.w3.org/2003/05/soap-envelope"
  xmlns:trt="http://www.onvif.org/ver10/media/wsdl" xmlns:tt="http://www.onvif.org/ver10/schema">
  <SOAP-ENV:Body>
    <trt:GetProfilesResponse>
      <trt:Profiles token="main" fixed="true">
        <tt:Name>MainStream</tt:Name>
        <tt:VideoEncoderConfiguration token="vec1">
          <tt:Encoding>H264</tt:Encoding>
          <tt:Resolution><tt:Width>1920</tt:Width><tt:Height>1080</tt:Height></tt:Resolution>
          <tt:RateControl><tt:FrameRateLimit>25</tt:FrameRateLimit></tt:RateControl>
        </tt:VideoEncoderConfiguration>
      </trt:Profiles>
      <trt:Profiles token="audio" fixed="false">
        <tt:Name>AudioOnly</tt:Name>
        <tt:AudioEncoderConfiguration token="aec1"/>
      </trt:Profiles>
    </trt:GetProfilesResponse>
  </SOAP-ENV:Body>
</SOAP-ENV:Envelope>"""

STREAM_XML = """<?xml version="1.0" encoding="UTF-8"?>
<SOAP-ENV:Envelope xmlns:SOAP-ENV="http://www.w3.org/2003/05/soap-envelope"
  xmlns:trt="http://www.onvif.org/ver10/media/wsdl" xmlns:tt="http://www.onvif.org/ver10/schema">
  <SOAP-ENV:Body>
    <trt:GetStreamUriResponse>
      <trt:MediaUri>
        <tt:Uri>rtsp://192.168.1.10:554/Streaming/Channels/101</tt:Uri>
        <tt:InvalidAfterConnect>false</tt:InvalidAfterConnect>
      </trt:MediaUri>
    </trt:GetStreamUriResponse>
  </SOAP-ENV:Body>
</SOAP-ENV:Envelope>"""

INFO_XML = """<?xml version="1.0" encoding="UTF-8"?>
<SOAP-ENV:Envelope xmlns:SOAP-ENV="http://www.w3.org/2003/05/soap-envelope"
  xmlns:tds="http://www.onvif.org/ver10/device/wsdl">
  <SOAP-ENV:Body>
    <tds:GetDeviceInformationResponse>
      <tds:Manufacturer>Reolink</tds:Manufacturer>
      <tds:Model>CX410</tds:Model>
      <tds:FirmwareVersion>1.2.3</tds:FirmwareVersion>
      <tds:SerialNumber>ABC123</tds:SerialNumber>
      <tds:HardwareId>42</tds:HardwareId>
    </tds:GetDeviceInformationResponse>
  </SOAP-ENV:Body>
</SOAP-ENV:Envelope>"""


def _fake_call(xml: str):
    root = ET.fromstring(xml)

    def fake(xaddr, body, username="", password="", **kwargs):
        return root

    return fake


def test_security_header_uses_password_digest() -> None:
    header = _security_header("admin", "secret")
    assert "UsernameToken" in header
    assert "<wsse:Username>admin</wsse:Username>" in header
    assert onvif.PASSWORD_DIGEST in header
    assert "<wsse:Nonce" in header
    assert "<wsu:Created>" in header
    assert _security_header("", "secret") == ""


def test_normalize_xaddr() -> None:
    assert normalize_xaddr("http://192.168.1.10/onvif/device_service") == "http://192.168.1.10/onvif/device_service"
    assert normalize_xaddr("192.168.1.10") == "http://192.168.1.10/onvif/device_service"
    assert normalize_xaddr(host="10.0.0.5", port=8080) == "http://10.0.0.5:8080/onvif/device_service"
    assert normalize_xaddr(host="10.0.0.5", scheme="https") == "https://10.0.0.5/onvif/device_service"
    with pytest.raises(ValueError):
        normalize_xaddr()


def test_get_profiles_filters_audio_only(monkeypatch) -> None:
    monkeypatch.setattr(onvif, "_call", _fake_call(PROFILES_XML))
    profiles = get_profiles("http://cam/onvif/device_service")
    assert profiles == [
        {
            "token": "main",
            "name": "MainStream",
            "encoding": "H264",
            "width": 1920,
            "height": 1080,
            "fps": 25,
        }
    ]


def test_get_stream_uri(monkeypatch) -> None:
    monkeypatch.setattr(onvif, "_call", _fake_call(STREAM_XML))
    uri = get_stream_uri("http://cam/onvif/device_service", "main")
    assert uri == "rtsp://192.168.1.10:554/Streaming/Channels/101"


def test_get_device_information(monkeypatch) -> None:
    monkeypatch.setattr(onvif, "_call", _fake_call(INFO_XML))
    info = get_device_information("http://cam/onvif/device_service")
    assert info["manufacturer"] == "Reolink"
    assert info["model"] == "CX410"
    assert info["firmware"] == "1.2.3"
    assert info["serial"] == "ABC123"


def test_with_credentials() -> None:
    assert (
        with_credentials("rtsp://192.168.1.10:554/s1", "admin", "p@ss/word")
        == "rtsp://admin:p%40ss%2Fword@192.168.1.10:554/s1"
    )
    # Existing credentials are kept.
    assert with_credentials("rtsp://u:p@host/s", "admin", "x") == "rtsp://u:p@host/s"
    assert with_credentials("", "admin", "x") == ""


def test_probe_resolves_streams(monkeypatch) -> None:
    monkeypatch.setattr(
        onvif,
        "get_device_information",
        lambda *args, **kwargs: {"manufacturer": "Dahua", "model": "2441", "firmware": "", "serial": ""},
    )
    monkeypatch.setattr(
        onvif,
        "get_profiles",
        lambda *args, **kwargs: [{"token": "main", "name": "Main", "encoding": "H264", "width": 4, "height": 3, "fps": 10}],
    )
    monkeypatch.setattr(
        onvif,
        "get_stream_uri",
        lambda *args, **kwargs: "rtsp://10.0.0.5:554/live",
    )
    device = probe(host="10.0.0.5", username="admin", password="pw")
    assert device.address == "10.0.0.5"
    assert device.model == "2441"
    assert device.profiles[0]["stream_uri"] == "rtsp://admin:pw@10.0.0.5:554/live"


def test_resolve_stream_uri_uses_profile_token(monkeypatch) -> None:
    calls: list[str] = []

    def fake_uri(xaddr, token, username, password, **kwargs):
        calls.append(token)
        return "rtsp://10.0.0.5:554/live"

    monkeypatch.setattr(onvif, "get_stream_uri", fake_uri)
    uri = resolve_stream_uri(
        {
            "host": "10.0.0.5",
            "username": "admin",
            "password": "pw",
            "profile_token": "main",
        }
    )
    assert calls == ["main"]
    assert uri == "rtsp://admin:pw@10.0.0.5:554/live"


def test_discovery_deduplicates_xaddrs(monkeypatch) -> None:
    class FakeService:
        def __init__(self, addrs):
            self._addrs = addrs

        def getXAddrs(self):
            return self._addrs

    class FakeWSD:
        def start(self):
            pass

        def stop(self):
            pass

        def searchServices(self, types=None, timeout=0):
            return [
                FakeService(["http://192.168.1.10/onvif/device_service"] * 2),
                FakeService(["http://192.168.1.11/onvif/device_service", "urn:uuid:not-a-url"]),
            ]

    discovery_mod = types.ModuleType("wsdiscovery.discovery")
    discovery_mod.ThreadedWSDiscovery = FakeWSD
    ws_mod = types.ModuleType("wsdiscovery")
    ws_mod.QName = lambda ns, name: (ns, name)
    ws_mod.discovery = discovery_mod
    monkeypatch.setitem(sys.modules, "wsdiscovery", ws_mod)
    monkeypatch.setitem(sys.modules, "wsdiscovery.discovery", discovery_mod)
    monkeypatch.setattr(onvif, "wsdiscovery_available", lambda: True)

    devices = OnvifDiscovery(timeout=1).discover()
    assert [device.xaddr for device in devices] == [
        "http://192.168.1.10/onvif/device_service",
        "http://192.168.1.11/onvif/device_service",
    ]


def test_onvif_config_round_trips(settings_store) -> None:
    onvif_config = {
        "xaddr": "http://192.168.1.10/onvif/device_service",
        "profile_token": "main",
        "username": "admin",
        "password": "pw",
    }
    settings_store.update(
        {
            "cameras": {
                "primary": {
                    "type": "ip",
                    "source": "rtsp://192.168.1.10:554/live",
                    "backend": "onvif",
                    "onvif_config": onvif_config,
                }
            }
        }
    )
    camera = settings_store.get().cameras["primary"]
    assert camera.type == "ip"
    assert camera.backend == "onvif"
    assert camera.onvif_config == onvif_config


def test_probe_endpoint_hides_password(admin, monkeypatch) -> None:
    client, csrf, _user = admin
    device = OnvifDevice(
        address="10.0.0.5",
        port=80,
        model="TestCam",
        xaddr="http://10.0.0.5/onvif/device_service",
        profiles=[{"token": "main", "stream_uri": "rtsp://admin:pw@10.0.0.5/live"}],
    )
    monkeypatch.setattr("app.onvif.probe", lambda **kwargs: device)
    response = client.post(
        "/api/camera/onvif/probe",
        json={"xaddr": device.xaddr, "username": "admin", "password": "pw"},
        headers={"x-csrf-token": csrf},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["device"]["model"] == "TestCam"
    assert "password" not in payload["device"]
    assert "pw" not in str(payload["device"]).replace("pw@", "")

    missing_csrf = client.post("/api/camera/onvif/probe", json={"xaddr": device.xaddr})
    assert missing_csrf.status_code in (401, 403)

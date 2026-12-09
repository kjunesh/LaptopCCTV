"""Low-latency live streaming: timestamped WebSocket A/V plus MJPEG fallback.

Protocol (binary WebSocket messages)
------------------------------------
Video frame::

    b"V" | camera index (uint8) | timestamp (float64, big endian) | frame_id (uint64) | JPEG bytes

Audio packet::

    b"A" | timestamp (float64, big endian) | sequence (uint32) | PCM16 mono 16 kHz

Timestamps are ``time.monotonic()`` values on the server, taken from the same
clock for audio and video.  The browser estimates the server/client clock
offset and uses it to schedule both streams against one shared timeline, which
keeps A/V synchronized even when JPEG frames and small audio packets arrive
with different network latency.

Control messages are JSON text: ``{"type": "audio", "enabled": true}``,
``{"type": "profile", "profile": "lo"}`` and ``{"type": "ping", "t": 123.4}``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import struct
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Optional

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response, StreamingResponse

from .audio import AudioPacket, TalkbackPlayer
from .camera import StreamFrame
from .security import AuthContext, SESSION_COOKIE, get_current_user

if TYPE_CHECKING:
    from .state import AppServices

LOG = logging.getLogger("laptopcctv.streaming")

router = APIRouter(tags=["streaming"])
_VIDEO_HEADER = struct.Struct(">dQ")
_AUDIO_HEADER = struct.Struct(">dI")
_MJPEG_BOUNDARY = "laptopcctvframe"


def _get_camera_ids(services: AppServices) -> list[str]:
    """Get all configured camera IDs (disabled cameras stay in the wire protocol)."""
    return [cam.id for cam in services.multi_cam.list_cameras()]


def _get_camera_index_map(services: AppServices) -> dict[str, int]:
    """Map camera IDs to sequential indices for wire protocol."""
    return {cam.id: i for i, cam in enumerate(services.multi_cam.list_cameras())}


def _default_camera_id(services: AppServices) -> str:
    """Prefer the first enabled camera for single-camera endpoints."""

    cameras = services.multi_cam.list_cameras()
    for cam in cameras:
        if cam.enabled:
            return cam.id
    return cameras[0].id if cameras else ""


@dataclass
class LiveClient:
    id: str
    profile: str
    want_audio: bool
    video_queues: dict[str, "asyncio.Queue[StreamFrame]"]
    audio_queue: "asyncio.Queue[AudioPacket]"
    user: str
    ip: str
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    connected_at: float = field(default_factory=time.monotonic)
    frames_sent: int = 0
    audio_sent: int = 0
    video_bytes: int = 0
    audio_bytes: int = 0
    dropped_video: int = 0
    dropped_audio: int = 0
    last_frame_ids: dict[str, int] = field(default_factory=dict)
    last_activity: float = field(default_factory=time.monotonic)


class LiveHub:
    """Fan-out from capture threads to any number of WebSocket viewers."""

    def __init__(self) -> None:
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._lock = threading.RLock()
        self._clients: dict[str, LiveClient] = {}
        self._frames_published = 0
        self._audio_published = 0
        self._video_bytes = 0
        self._last_frame_at = 0.0
        self._last_frame: Optional[StreamFrame] = None
        self._last_frames: dict[str, StreamFrame] = {}
        self._audio_seq = 0

    # ------------------------------------------------------------------ setup
    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        with self._lock:
            self._loop = loop

    @property
    def viewer_count(self) -> int:
        with self._lock:
            return len(self._clients)

    def _schedule(self, callback, *args: Any) -> None:  # type: ignore[no-untyped-def]
        with self._lock:
            loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(callback, *args)
        except RuntimeError:
            pass

    # -------------------------------------------------------------- publishing
    def publish_video(self, frame: StreamFrame) -> None:
        with self._lock:
            self._last_frame = frame
            self._last_frames[frame.camera_id] = frame
            self._last_frame_at = time.monotonic()
            self._frames_published += 1
            self._video_bytes += len(frame.jpeg)
        self._schedule(self._fanout_video, frame)

    def publish_audio(self, packet: AudioPacket) -> None:
        with self._lock:
            self._audio_published += 1
            self._audio_seq = (self._audio_seq + 1) & 0xFFFFFFFF
            seq = self._audio_seq
        self._schedule(self._fanout_audio, packet, seq)

    def _fanout_video(self, frame: StreamFrame) -> None:
        with self._lock:
            clients = [client for client in self._clients.values() if client.profile == frame.profile]
        for client in clients:
            if frame.frame_id == client.last_frame_ids.get(frame.camera_id):
                continue
            queue = client.video_queues.get(frame.camera_id)
            if queue is None:
                continue
            try:
                while True:
                    try:
                        queue.get_nowait()
                        client.dropped_video += 1
                    except asyncio.QueueEmpty:
                        break
                queue.put_nowait(frame)
            except (asyncio.QueueFull, RuntimeError):
                client.dropped_video += 1

    def _fanout_audio(self, packet: AudioPacket, seq: int) -> None:
        with self._lock:
            clients = [client for client in self._clients.values() if client.want_audio]
        for client in clients:
            try:
                while client.audio_queue.full():
                    try:
                        client.audio_queue.get_nowait()
                        client.dropped_audio += 1
                    except asyncio.QueueEmpty:
                        break
                client.audio_queue.put_nowait(packet)
            except (asyncio.QueueFull, RuntimeError):
                client.dropped_audio += 1

    # ------------------------------------------------------------- connection
    def register(
        self,
        user: AuthContext,
        ip: str,
        profile: str,
        want_audio: bool,
        camera_ids: list[str],
    ) -> LiveClient:
        client = LiveClient(
            id=uuid.uuid4().hex[:12],
            profile=profile if profile in {"hi", "lo"} else "hi",
            want_audio=want_audio,
            video_queues={camera_id: asyncio.Queue(maxsize=1) for camera_id in camera_ids},
            audio_queue=asyncio.Queue(maxsize=64),
            user=user.username,
            ip=ip,
        )
        with self._lock:
            self._clients[client.id] = client
            count = len(self._clients)
        LOG.info(
            "Live viewer connected: %s (%s, profile=%s, audio=%s, %s viewers)",
            user.username,
            ip or "unknown",
            client.profile,
            want_audio,
            count,
        )
        return client

    def unregister(self, client: LiveClient) -> None:
        with self._lock:
            self._clients.pop(client.id, None)
            count = len(self._clients)
        LOG.info(
            "Live viewer disconnected: %s (sent %s frames / %s audio packets, %s viewers)",
            client.user,
            client.frames_sent,
            client.audio_sent,
            count,
        )

    def status(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            clients = list(self._clients.values())
            last = self._last_frame
            return {
                "viewers": len(clients),
                "profiles": {
                    "hi": sum(1 for c in clients if c.profile == "hi"),
                    "lo": sum(1 for c in clients if c.profile == "lo"),
                },
                "audio_listeners": sum(1 for c in clients if c.want_audio),
                "frames_published": self._frames_published,
                "audio_packets_published": self._audio_published,
                "video_megabytes": round(self._video_bytes / 1024 / 1024, 2),
                "last_frame_age_s": round(now - self._last_frame_at, 2) if self._last_frame_at else None,
                "last_frame": {
                    "camera_id": last.camera_id,
                    "profile": last.profile,
                    "width": last.width,
                    "height": last.height,
                    "frame_id": last.frame_id,
                }
                if last
                else None,
                "last_frames": {
                    camera_id: {
                        "profile": frame.profile,
                        "width": frame.width,
                        "height": frame.height,
                        "frame_id": frame.frame_id,
                    }
                    for camera_id, frame in self._last_frames.items()
                },
                "clients": [
                    {
                        "user": c.user,
                        "ip": c.ip,
                        "profile": c.profile,
                        "audio": c.want_audio,
                        "connected_s": int(now - c.connected_at),
                        "frames": c.frames_sent,
                        "audio_packets": c.audio_sent,
                        "dropped_video": c.dropped_video,
                        "dropped_audio": c.dropped_audio,
                    }
                    for c in clients
                ],
            }


# --------------------------------------------------------------------- helpers
def _services(websocket_or_request) -> AppServices:  # type: ignore[no-untyped-def]
    return websocket_or_request.app.state.services


def _get_camera(services: AppServices, camera_id: str):
    """Get camera source by ID from MultiCameraManager."""
    cam = services.multi_cam.get_camera(camera_id)
    if cam is None:
        raise HTTPException(status_code=400, detail=f"Unknown camera: {camera_id}")
    return cam


def _client_ip(services: AppServices, headers, remote: Optional[str]) -> str:  # type: ignore[no-untyped-def]
    if services.startup.trust_proxy:
        forwarded = headers.get("x-forwarded-for") or headers.get("x-real-ip")
        if forwarded:
            return forwarded.split(",", 1)[0].strip()
    return remote or ""


def _ws_origin_allowed(services: AppServices, websocket: WebSocket) -> bool:
    return services.security.origin_allowed(
        websocket.headers.get("origin", ""),
        websocket.headers.get("host", ""),
        websocket.headers.get("x-forwarded-host", ""),
    )


async def _send_json(client: LiveClient, websocket: WebSocket, payload: dict[str, Any]) -> None:
    async with client.send_lock:
        await asyncio.wait_for(websocket.send_text(json.dumps(payload, separators=(",", ":"))), timeout=10)


async def _video_sender(client: LiveClient, websocket: WebSocket, camera_id: str, camera_index_map: dict[str, int]) -> None:
    queue = client.video_queues[camera_id]
    while True:
        frame = await queue.get()
        cam_idx = camera_index_map.get(frame.camera_id, frame.camera_index)
        payload = (
            b"V"
            + bytes((cam_idx & 0xFF,))
            + _VIDEO_HEADER.pack(frame.timestamp, frame.frame_id)
            + frame.jpeg
        )
        async with client.send_lock:
            await asyncio.wait_for(websocket.send_bytes(payload), timeout=10)
        client.frames_sent += 1
        client.video_bytes += len(payload)
        client.last_frame_ids[camera_id] = frame.frame_id
        client.last_activity = time.monotonic()


async def _audio_sender(client: LiveClient, websocket: WebSocket) -> None:
    seq = 0
    while True:
        packet = await client.audio_queue.get()
        if not client.want_audio:
            continue
        seq = (seq + 1) & 0xFFFFFFFF
        payload = b"A" + _AUDIO_HEADER.pack(packet.timestamp, seq) + packet.pcm16
        async with client.send_lock:
            await asyncio.wait_for(websocket.send_bytes(payload), timeout=10)
        client.audio_sent += 1
        client.audio_bytes += len(payload)
        client.last_activity = time.monotonic()


async def _heartbeat(client: LiveClient, websocket: WebSocket) -> None:
    while True:
        await asyncio.sleep(5.0)
        await _send_json(
            client,
            websocket,
            {
                "type": "stats",
                "frames_sent": client.frames_sent,
                "audio_sent": client.audio_sent,
                "dropped_video": client.dropped_video,
                "dropped_audio": client.dropped_audio,
                "connected_s": int(time.monotonic() - client.connected_at),
            },
        )


@router.websocket("/ws/live")
async def live_websocket(websocket: WebSocket, profile: str = "hi", audio: bool = True) -> None:
    services = _services(websocket)
    ip = _client_ip(services, websocket.headers, websocket.client.host if websocket.client else "")
    if not services.security.ip_allowed(ip):
        await websocket.close(code=4403)
        return
    if not _ws_origin_allowed(services, websocket):
        await websocket.close(code=4403)
        return
    token = websocket.cookies.get(SESSION_COOKIE, "")
    user = services.security.session_from_token(token)
    if user is None:
        await websocket.close(code=4401)
        return
    if profile not in {"hi", "lo"}:
        profile = "hi"

    # Get active camera IDs
    camera_ids = _get_camera_ids(services)
    camera_index_map = _get_camera_index_map(services)

    hub = services.hub
    hub.bind(asyncio.get_running_loop())
    client = hub.register(user, ip, profile, bool(audio), camera_ids)
    await websocket.accept()

    camera_statuses = services.camera_statuses()
    cameras = [
        {
            "camera_id": status.get("camera_id", "primary"),
            "camera_index": camera_index_map.get(status.get("camera_id", "primary"), 0),
            "enabled": status.get("enabled", True),
            "online": status.get("online", False),
            "name": status.get("name", "Camera"),
            "width": status.get("width", 0),
            "height": status.get("height", 0),
            "fps": status.get("fps", 0),
            "simulated": status.get("simulated", False),
            "motion": status.get("motion", {}),
            "error": status.get("error", ""),
        }
        for status in camera_statuses
        if status.get("camera_id") in camera_ids
    ]
    primary = next((item for item in cameras if item["camera_id"] == camera_ids[0]), cameras[0] if cameras else {})
    await _send_json(
        client,
        websocket,
        {
            "type": "hello",
            "viewer_id": client.id,
            "profile": client.profile,
            "server_mono": time.monotonic(),
            "server_time": time.time(),
            "camera": primary,
            "cameras": cameras,
            "audio": {
                "enabled": services.audio.live_enabled(),
                "sample_rate": 16000,
                "channels": 1,
            },
            "protocol": {"video": "V:B>dQ", "audio": "A:>dI", "sample_rate": 16000},
        },
    )

    senders = [
        asyncio.create_task(
            _video_sender(client, websocket, camera_id, camera_index_map),
            name=f"live-video-{camera_id}-{client.id}",
        )
        for camera_id in camera_ids
    ]
    senders.extend(
        [
            asyncio.create_task(_audio_sender(client, websocket), name=f"live-audio-{client.id}"),
            asyncio.create_task(_heartbeat(client, websocket), name=f"live-heartbeat-{client.id}"),
        ]
    )
    try:
        while True:
            raw = await websocket.receive_text()
            client.last_activity = time.monotonic()
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(message, dict):
                continue
            kind = str(message.get("type", ""))
            if kind == "ping":
                await _send_json(
                    client,
                    websocket,
                    {"type": "pong", "t": message.get("t"), "server_mono": time.monotonic()},
                )
            elif kind == "audio":
                client.want_audio = bool(message.get("enabled", True))
                while not client.audio_queue.empty():
                    try:
                        client.audio_queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break
            elif kind == "profile":
                new_profile = str(message.get("profile", client.profile))
                if new_profile in {"hi", "lo"}:
                    client.profile = new_profile
                    await _send_json(client, websocket, {"type": "profile", "profile": new_profile})
    except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
        pass
    except Exception:
        LOG.debug("Live websocket closed with an error", exc_info=True)
    finally:
        for task in senders:
            task.cancel()
        await asyncio.gather(*senders, return_exceptions=True)
        hub.unregister(client)


# ---------------------------------------------------------------- talkback
_talk_lock = threading.Lock()
_talk_player: Optional[TalkbackPlayer] = None


@router.websocket("/ws/talk")
async def talk_websocket(websocket: WebSocket) -> None:
    global _talk_player
    services = _services(websocket)
    ip = _client_ip(services, websocket.headers, websocket.client.host if websocket.client else "")
    if not services.security.ip_allowed(ip):
        await websocket.close(code=4403)
        return
    if not _ws_origin_allowed(services, websocket):
        await websocket.close(code=4403)
        return
    token = websocket.cookies.get(SESSION_COOKIE, "")
    user = services.security.session_from_token(token)
    if user is None:
        await websocket.close(code=4401)
        return

    with _talk_lock:
        if _talk_player is not None:
            await websocket.close(code=4409)
            return
        player = TalkbackPlayer()
        if not player.start():
            await websocket.close(code=4500)
            return
        _talk_player = player

    await websocket.accept()
    try:
        while True:
            data = await websocket.receive_bytes()
            player.feed(data)
    except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
        pass
    except Exception:
        LOG.debug("Talk websocket closed with an error", exc_info=True)
    finally:
        player.stop()
        with _talk_lock:
            if _talk_player is player:
                _talk_player = None


# ---------------------------------------------------------------------- MJPEG
def _validate_profile(profile: str) -> str:
    if profile not in {"hi", "lo"}:
        raise HTTPException(status_code=400, detail="profile must be 'hi' or 'lo'")
    return profile


@router.get("/api/stream/mjpeg")
async def mjpeg_stream(
    request: Request,
    profile: str = "lo",
    camera: str = "",
    _user: AuthContext = Depends(get_current_user),
) -> StreamingResponse:
    """Multipart MJPEG stream for external players and low-power browsers."""

    services: AppServices = request.app.state.services
    profile = _validate_profile(profile)
    if not camera:
        camera = _default_camera_id(services)
    manager = _get_camera(services, camera)

    async def generator():
        last_id = -1
        idle_logged = False
        while True:
            if await request.is_disconnected():
                break
            frame = await anyio.to_thread.run_sync(
                lambda: manager.wait_jpeg(profile, last_id, 5.0)
            )
            if frame is None:
                if not idle_logged:
                    LOG.debug("MJPEG client waiting for camera frames")
                    idle_logged = True
                continue
            idle_logged = False
            last_id = frame.frame_id
            yield (
                b"--"
                + _MJPEG_BOUNDARY.encode()
                + b"\r\nContent-Type: image/jpeg\r\nContent-Length: "
                + str(len(frame.jpeg)).encode()
                + b"\r\nX-Frame-Timestamp: "
                + f"{frame.timestamp:.3f}".encode()
                + b"\r\n\r\n"
                + frame.jpeg
                + b"\r\n"
            )

    return StreamingResponse(
        generator(),
        media_type=f"multipart/x-mixed-replace; boundary={_MJPEG_BOUNDARY}",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "close",
        },
    )


@router.get("/api/stream/snapshot.jpg")
def live_snapshot(
    request: Request,
    quality: int = 90,
    width: int = 0,
    camera: str = "",
    _user: AuthContext = Depends(get_current_user),
) -> Response:
    services: AppServices = request.app.state.services
    if not camera:
        camera = _default_camera_id(services)
    manager = _get_camera(services, camera)
    jpeg = manager.snapshot_jpeg(
        quality=max(40, min(95, quality)),
        max_width=width if width and width >= 160 else None,
    )
    if jpeg is None:
        raise HTTPException(status_code=503, detail="Camera has not produced a frame yet")
    return Response(
        jpeg,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "Content-Disposition": 'inline; filename="snapshot.jpg"',
        },
    )


@router.get("/api/stream/status")
def stream_status(
    request: Request, _user: AuthContext = Depends(get_current_user)
) -> dict[str, Any]:
    services: AppServices = request.app.state.services
    statuses = services.camera_statuses()
    primary_id = _default_camera_id(services)
    return {
        "camera": next((s for s in statuses if s.get("camera_id") == primary_id), {}),
        "cameras": statuses,
        "secondary_camera": next(
            (s for s in statuses if s.get("camera_id") == "secondary"), None
        ),
        "audio": services.audio.status(),
        "hub": services.hub.status(),
    }

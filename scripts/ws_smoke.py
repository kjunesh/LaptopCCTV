"""Verify the live WebSocket protocol against a running instance.

Usage:
    python scripts/ws_smoke.py [base_url]

Credentials default to the smoke-test account but can be overridden with
LAPTOP_CCTV_SMOKE_USER and LAPTOP_CCTV_SMOKE_PASS.
"""

from __future__ import annotations

import asyncio
import json
import os
import struct
import sys

import httpx
import websockets

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8099").rstrip("/")
WS = BASE.replace("http://", "ws://").replace("https://", "wss://") + "/ws/live?profile=hi"
USERNAME = os.environ.get("LAPTOP_CCTV_SMOKE_USER", "smokeadmin")
PASSWORD = os.environ.get("LAPTOP_CCTV_SMOKE_PASS", "SmokeTest12345")
FRAMES_PER_CAMERA = 3


async def main() -> int:
    async with httpx.AsyncClient(base_url=BASE, timeout=20.0) as client:
        response = await client.post("/api/auth/login", json={"username": USERNAME, "password": PASSWORD})
        response.raise_for_status()
        cookie = "; ".join(f"{key}={value}" for key, value in client.cookies.items())

    async with websockets.connect(WS, additional_headers={"Cookie": cookie}, max_size=4 * 1024 * 1024) as socket:
        hello = json.loads(await asyncio.wait_for(socket.recv(), timeout=10))
        if hello.get("type") != "hello":
            print("FAIL: expected hello, got", hello)
            return 1
        protocol = hello.get("protocol", {})
        if protocol.get("video") != "V:B>dQ":
            print("FAIL: unexpected video protocol", protocol)
            return 1
        cameras = hello.get("cameras") or []
        if not cameras:
            print("FAIL: hello did not list any cameras")
            return 1
        enabled = {
            camera.get("camera_index", 0): camera.get("camera_id", "primary")
            for camera in cameras
            if camera.get("enabled", True)
        }
        print("OK   hello:", {"viewer_id": hello.get("viewer_id"), "cameras": cameras})
        await socket.send(json.dumps({"type": "ping", "t": 1.0}))

        video: dict[int, int] = {index: 0 for index in enabled}
        audio = pong = 0
        require_audio = bool(hello.get("audio", {}).get("enabled"))
        for _ in range(200):
            message = await asyncio.wait_for(socket.recv(), timeout=10)
            if isinstance(message, bytes):
                kind = chr(message[0])
                if kind == "V":
                    if len(message) < 18:
                        print("FAIL: video frame is too short")
                        return 1
                    camera_index = message[1]
                    timestamp, frame_id = struct.unpack(">dQ", message[2:18])
                    if message[18:20] != b"\xff\xd8":
                        print("FAIL: video payload is not JPEG")
                        return 1
                    if camera_index not in video:
                        print("FAIL: frame for an unknown/disabled camera", camera_index)
                        return 1
                    video[camera_index] += 1
                    if video[camera_index] == 1:
                        print(
                            f"OK   first frame camera={enabled[camera_index]} "
                            f"id={frame_id} ts={timestamp:.3f} bytes={len(message) - 18}"
                        )
                elif kind == "A":
                    timestamp, sequence = struct.unpack(">dI", message[1:13])
                    pcm = message[13:]
                    if not pcm or len(pcm) % 2:
                        print("FAIL: invalid PCM payload")
                        return 1
                    audio += 1
                else:
                    print("FAIL: unknown binary kind", kind)
                    return 1
            else:
                payload = json.loads(message)
                if payload.get("type") == "pong":
                    pong += 1

            if all(count >= FRAMES_PER_CAMERA for count in video.values()) and pong >= 1:
                if not require_audio or audio >= 2:
                    break

        print(f"OK   frames={video} audio_packets={audio} pong={pong}")
        if any(count < FRAMES_PER_CAMERA for count in video.values()):
            print("FAIL: insufficient frames from one or more cameras")
            return 1
        if pong < 1:
            print("FAIL: no pong")
            return 1
        if require_audio and audio < 2:
            print("FAIL: insufficient audio packets")
            return 1

        await socket.send(json.dumps({"type": "profile", "profile": "lo"}))
        for _ in range(30):
            message = await asyncio.wait_for(socket.recv(), timeout=10)
            if isinstance(message, str):
                payload = json.loads(message)
                if payload.get("type") == "profile":
                    print("OK   profile switch:", payload)
                    break
        else:
            print("FAIL: no profile acknowledgement")
            return 1

    print("\nWebSocket smoke checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

"""Verify the live WebSocket protocol against a running instance.

Usage:
    python scripts/ws_smoke.py [base_url]
"""

from __future__ import annotations

import asyncio
import json
import struct
import sys

import httpx
import websockets

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8099").rstrip("/")
WS = BASE.replace("http://", "ws://").replace("https://", "wss://") + "/ws/live?profile=hi"
USERNAME = "smokeadmin"
PASSWORD = "SmokeTest12345"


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
        print("OK   hello:", {k: hello[k] for k in ("type", "server_mono", "camera") if k in hello})
        await socket.send(json.dumps({"type": "ping", "t": 1.0}))

        video = audio = pong = 0
        for _ in range(80):
            message = await asyncio.wait_for(socket.recv(), timeout=10)
            if isinstance(message, bytes):
                kind = chr(message[0])
                if kind == "V":
                    timestamp, frame_id = struct.unpack(">dQ", message[1:17])
                    assert message[17:19] == b"\xff\xd8", "video payload is not JPEG"
                    video += 1
                    if video == 1:
                        print(f"OK   first video frame: id={frame_id} ts={timestamp:.3f} bytes={len(message) - 17}")
                elif kind == "A":
                    timestamp, sequence = struct.unpack(">dI", message[1:13])
                    pcm = message[13:]
                    assert len(pcm) % 2 == 0 and pcm, "invalid PCM payload"
                    audio += 1
                    if audio == 1:
                        print(f"OK   first audio packet: seq={sequence} ts={timestamp:.3f} samples={len(pcm) // 2}")
                else:
                    print("FAIL: unknown binary kind", kind)
                    return 1
            else:
                payload = json.loads(message)
                if payload.get("type") == "pong":
                    pong += 1
            if video >= 5 and pong >= 1 and audio >= 3:
                break

        print(f"OK   frames={video} audio_packets={audio} pong={pong}")
        if video < 3 or pong < 1 or audio < 2:
            print("FAIL: insufficient frames, audio packets or no pong")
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

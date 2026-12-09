# API and WebSocket protocol

The dashboard is a thin client over a JSON HTTP API. Interactive OpenAPI docs
are disabled by default. Start the server with `LAPTOP_CCTV_DOCS=1` to expose
Swagger at `/api/docs` and the schema at `/api/openapi.json`.

Base URL in these examples: `http://127.0.0.1:8080`.

## Conventions

- JSON bodies use `Content-Type: application/json`.
- Timestamps in responses are ISO 8601 UTC with a trailing `Z`.
- Dates in query parameters accept `YYYY-MM-DD` or ISO 8601. `date_to` with a
  date-only value includes the whole day.
- Pagination: `page` starts at 1, `page_size` is 1-100 (default 24, logs 50).
  Responses include `page`, `page_size`, `total` and `pages`.
- Errors are `{"detail": "message"}` with an appropriate status code.
- Mutating requests require authentication **and** the `X-CSRF-Token` header.
- Requests with a body larger than 2 MB get `413`.
- A request whose `Origin` header does not match the server (or configured
  public URL) gets `403`.

### Status codes

| Code | Meaning |
| --- | --- |
| `200` | Success |
| `400` | Validation error or invalid operation |
| `401` | Not signed in |
| `403` | Wrong role, CSRF failure, blocked IP/origin or invalid setup token |
| `404` | Object or file not found |
| `409` | Setup already done, recording still processing, etc. |
| `413` | Request body too large |
| `429` | Login lockout; see `Retry-After` |
| `503` | Camera has not produced a frame yet |

## Authentication flow

### Check state

```http
GET /api/auth/session
```

Anonymous response:

```json
{
  "authenticated": false,
  "setup_required": true,
  "version": "3.0.0",
  "public_url": ""
}
```

After login, the response also includes `user`, `csrf_token` and
`csrf_header` (`x-csrf-token`). The session cookie is `HttpOnly`; clients must
use this endpoint (or the login response) to obtain the CSRF token.

### First-run setup

```http
GET /api/setup/info
POST /api/setup
```

`GET /api/setup/info` returns `setup_required`, `token_path`, `data_dir` and
`version`. The token path is hidden from non-loopback clients.

```json
{
  "token": "the-contents-of-config/setup_token.txt",
  "username": "admin",
  "password": "at-least-10-chars-with-a-digit",
  "confirm": "at-least-10-chars-with-a-digit"
}
```

On success the response is `{"ok": true, "redirect": "/dashboard", "user": ...,
"csrf_token": "...", "csrf_header": "x-csrf-token"}` and a session cookie is set.
The setup token file is deleted.

### Login

```http
POST /api/auth/login
Content-Type: application/json

{"username": "admin", "password": "..."}
```

Success sets the session cookie and returns the same shape as setup. Wrong
credentials return `401`; repeated failures return `429`.

```http
POST /api/auth/logout
X-CSRF-Token: <token>
```

Revokes the current session and clears the cookie.

### Change own password

```http
POST /api/auth/password
X-CSRF-Token: <token>

{"current": "...", "new": "..."}
```

The new password must meet the policy and differ from the current one. Other
sessions for the user are revoked; the current session stays valid.

### Minimal curl example

```bash
BASE=http://127.0.0.1:8080
COOKIE=cookies.txt

curl -c "$COOKIE" -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"secret1234"}' \
  "$BASE/api/auth/login"

CSRF=$(curl -s -b "$COOKIE" "$BASE/api/auth/session" | jq -r .csrf_token)

curl -b "$COOKIE" -H "X-CSRF-Token: $CSRF" "$BASE/api/status"
```

## Settings

| Method | Path | Role | Purpose |
| --- | --- | --- | --- |
| GET | `/api/settings` | admin | Full settings, secret mask/status, startup info, live status and UI options |
| PUT | `/api/settings` | admin | Partial validated update; supports `clear_secrets` |
| POST | `/api/camera/restart?camera=primary\|secondary\|all` | admin | Reopen one or both capture devices |
| GET | `/api/camera/devices?backend=auto` | admin | Enumerate connected cameras and DirectShow source indices |
| POST | `/api/settings/test-alert` | admin | `{"channel":"telegram"}` or `{"channel":"email"}` |
| POST | `/api/ddns/update` | admin | Force a DDNS update |

`PUT` example:

```json
{
  "camera": {"source": "2", "width": 1920, "height": 1080},
  "secondary_camera": {"enabled": true, "source": "0", "name": "Laptop Webcam"},
  "recording": {"mode": "continuous", "segment_minutes": 15},
  "clear_secrets": ["ddns.password"]
}
```

The response is the same public shape as `GET` plus `"ok": true`. Invalid
fields return `400` with a human-readable message such as
`recording.segment_minutes: Input should be less than or equal to 120`.
See [CONFIGURATION.md](CONFIGURATION.md#runtime-settings-reference).

## Recordings

| Method | Path | Role | Purpose |
| --- | --- | --- | --- |
| GET | `/api/recordings` | viewer | List with filters and summary |
| GET | `/api/recordings/summary` | viewer | Storage summary only |
| GET | `/api/recordings/{id}` | viewer | Metadata plus linked events |
| GET | `/api/recordings/{id}/thumbnail` | viewer | JPEG poster |
| GET | `/api/recordings/{id}/file` | viewer | Inline MP4 with range support |
| GET | `/api/recordings/{id}/download` | viewer | Attachment download |
| DELETE | `/api/recordings/{id}` | admin | Delete a ready/failed file and its thumbnail |
| POST | `/api/recordings/delete` | admin | `{"ids":[1,2,3]}`, max 200; busy rows are skipped |

Query parameters for the list: `page`, `page_size`, `mode`
(`motion|continuous`), `status` (`recording|processing|ready|failed`),
`camera`, `q` (filename or camera substring), `date_from`, `date_to`.

A recording object:

```json
{
  "id": 19,
  "started_at": "2026-11-02T14:01:17Z",
  "ended_at": "2026-11-02T14:01:25Z",
  "mode": "motion",
  "status": "ready",
  "camera_name": "Front Door",
  "duration_s": 8.0,
  "duration_human": "0:08",
  "size_bytes": 211655,
  "size_human": "206.7 KB",
  "has_audio": true,
  "file": "2026-11-02_22-01-17_motion_9acb.mp4",
  "path": "recordings/2026-11-02/2026-11-02_22-01-17_motion_9acb.mp4",
  "available": true,
  "thumbnail_url": "/api/recordings/19/thumbnail",
  "file_url": "/api/recordings/19/file",
  "download_url": "/api/recordings/19/download",
  "error": null
}
```

`file` (inline) returns `409` while the row is not `ready`. The file response
supports `Range` requests so the browser can seek.

## Motion events

| Method | Path | Role | Purpose |
| --- | --- | --- | --- |
| GET | `/api/events` | viewer | List with filters and summary |
| GET | `/api/events/{id}` | viewer | Event plus linked recording metadata |
| GET | `/api/events/{id}/snapshot` | viewer | Inline JPEG |
| GET | `/api/events/{id}/snapshot/download` | viewer | JPEG attachment |
| DELETE | `/api/events/{id}` | admin | Delete event and snapshot |
| POST | `/api/events/delete` | admin | `{"ids":[...]}`, max 500 |

List filters: `page`, `page_size`, `camera`, `alerted` (`yes|no`),
`date_from`, `date_to`. Summary fields are `total`, `today` and `alerted`;
`motion` is the detector status.

Event object:

```json
{
  "id": 42,
  "occurred_at": "2026-11-02T14:01:17Z",
  "ended_at": "2026-11-02T14:01:25Z",
  "area_percent": 3.42,
  "camera_name": "Front Door",
  "alert_sent": true,
  "recording_id": 19,
  "snapshot_url": "/api/events/42/snapshot",
  "details": "{\"threshold_percent\": 25.0, \"source\": \"opencv\"}"
}
```

## Users

| Method | Path | Role | Purpose |
| --- | --- | --- | --- |
| GET | `/api/users` | admin | List users and allowed roles |
| POST | `/api/users` | admin | Create `{username, password, role}` |
| PATCH | `/api/users/{id}` | admin | Update `role` and/or `is_active` |
| POST | `/api/users/{id}/password` | admin | Reset password `{password}` |
| DELETE | `/api/users/{id}` | admin | Delete a user |

The last active administrator cannot be demoted, deactivated or deleted.
Users cannot delete or deactivate themselves. Role changes and deactivation
revoke that user's sessions. Passwords must be 10-128 characters with a letter
and a digit and must not contain the username.

## Logs and audit

| Method | Path | Role | Purpose |
| --- | --- | --- | --- |
| GET | `/api/logs/files` | admin | Available `*.log`/`*.txt` files, newest first |
| GET | `/api/logs?file=app.log&lines=300` | admin | Tail (max 2000 lines) |
| GET | `/api/logs/download?file=app.log` | admin | Download a log file |
| GET | `/api/audit` | admin | Paginated audit trail |

Audit filters: `page`, `page_size`, `q` (username/IP/detail substring),
`action`, `date_from`, `date_to`. The response includes the distinct `actions`
list for the filter UI. Log names are restricted to plain filenames in the logs
directory.

## System

| Method | Path | Role | Purpose |
| --- | --- | --- | --- |
| GET | `/api/status` | viewer | Live camera/audio/recording/hub/disk/alerts summary |
| GET | `/api/system/info?refresh=1` | admin | Full snapshot plus health checks |
| GET | `/api/system/qr.svg?target=lan\|local\|public` | admin | QR code SVG |
| GET | `/api/system/network?refresh=1` | admin | LAN/public URLs and DDNS status |
| GET | `/api/system/updates?refresh=1` | admin | Internet reachability and release-manifest check |
| POST | `/api/system/cleanup` | admin | Run retention now |

`/healthz` (unauthenticated) returns only:

```json
{"status": "ok", "version": "3.0.0", "uptime_s": 123, "camera_online": true}
```

Use `/api/status` for the dashboard and monitoring. It includes `camera` (the
primary feed) and `cameras` (primary plus the optional secondary feed), with
online state, FPS, resolution, motion, recorder queue, viewer counts, disk
usage, recording totals and alert counters. `/api/system/info` also reports
`health.secondary_camera_enabled` and `health.secondary_camera_online`. See the
response shape in the dashboard JavaScript or Swagger when
`LAPTOP_CCTV_DOCS=1`.

## Streaming

### WebSocket live A/V

```text
GET /ws/live?profile=hi|lo&audio=true|false
```

The WebSocket authenticates with the `laptopcctv_session` cookie. Missing or
expired sessions close with `4401`; a blocked IP or wrong origin closes with
`4403`. `profile` defaults to `hi`; invalid values are treated as `hi`.

The first text message is `hello`:

```json
{
  "type": "hello",
  "viewer_id": "a1b2c3d4e5f6",
  "profile": "hi",
  "server_mono": 123456.789,
  "server_time": 1762092077.123,
  "camera": {"camera_id": "primary", "camera_index": 0, "enabled": true,
             "online": true, "name": "Front Door", "width": 1280, "height": 720,
             "fps": 15, "simulated": false, "motion": {"enabled": true, "...": "..."}},
  "cameras": [
    {"camera_id": "primary", "camera_index": 0, "enabled": true, "online": true,
     "name": "Front Door", "width": 1280, "height": 720, "fps": 15},
    {"camera_id": "secondary", "camera_index": 1, "enabled": true, "online": true,
     "name": "Laptop Webcam", "width": 1280, "height": 720, "fps": 10}
  ],
  "audio": {"enabled": true, "sample_rate": 16000, "channels": 1},
  "protocol": {"video": "V:B>dQ", "audio": "A:>dI", "sample_rate": 16000}
}
```

`camera` mirrors the primary entry in `cameras` for backwards compatibility.
The optional secondary feed appears in `cameras` with `"camera_id":
"secondary"`. When it is disabled it is reported with `"enabled": false` and
`"online": false`; no secondary frames are sent.

Binary video message layout (big endian):

```text
byte 0      'V' (0x56)
byte 1      camera index: 0 = primary, 1 = secondary
bytes 2-9   timestamp: float64, server monotonic seconds
bytes 10-17 frame_id: uint64
bytes 18-   JPEG bytes
```

`_VIDEO_HEADER = struct.Struct(">dQ")` is 16 bytes; the camera byte precedes it,
so the JPEG starts at offset 18. Both cameras share one WebSocket and the same
timestamp clock.

Binary audio message layout:

```text
byte 0      'A' (0x41)
bytes 1-8   timestamp: float64, same server clock as video
bytes 9-12  sequence: uint32
bytes 13-   PCM16 little-endian, mono, 16 kHz
```

`_AUDIO_HEADER = struct.Struct(">dI")` is 12 bytes, so PCM starts at offset 13.
Audio and video timestamps come from the same `time.monotonic()` clock. The
browser estimates the client/server offset and schedules both streams on one
timeline; this is what keeps lip sync when network latency differs.

Text control messages from the client:

```json
{"type": "ping", "t": 123.4}
{"type": "audio", "enabled": false}
{"type": "profile", "profile": "lo"}
```

Server text messages:

```json
{"type": "pong", "t": 123.4, "server_mono": 123456.8}
{"type": "profile", "profile": "lo"}
{"type": "stats", "frames_sent": 100, "audio_sent": 200, "dropped_video": 0,
 "dropped_audio": 0, "connected_s": 30}
```

`stats` is sent every 5 seconds. Queues are intentionally small: stale video is
dropped so latency stays low. The client reconnects with exponential backoff if
the socket closes.

### MJPEG fallback

```text
GET /api/stream/mjpeg?profile=lo&camera=primary|secondary
```

Authenticated with the session cookie. Returns
`multipart/x-mixed-replace; boundary=laptopcctvframe`. Each part has
`Content-Type: image/jpeg`, `Content-Length` and `X-Frame-Timestamp` headers.
This works in `<img>` tags and external players that support MJPEG; it has no
audio. Use the low profile on slow links. `camera` defaults to `primary`;
requesting `secondary` while it is disabled returns `503`.

### Snapshot

```text
GET /api/stream/snapshot.jpg?quality=90&width=0&camera=primary|secondary
```

Returns the latest frame from the requested camera as JPEG. `quality` is
clamped to 40-95; `width` is optional and must be at least 160. Returns `503`
before the first frame arrives or when the requested camera is disabled.

### Stream status

```text
GET /api/stream/status
```

Returns `camera` (primary), `cameras`, `secondary_camera`, `audio` and `hub`
sections, including viewer counts and per-client statistics. This is useful for
diagnosing dropped frames.

## Pages

| Path | Description |
| --- | --- |
| `/` | Redirects to `/dashboard`, `/setup` or `/login` as appropriate |
| `/login` | Login page |
| `/setup` | First-run wizard (only while no users exist) |
| `/dashboard` | Live view and status cards |
| `/recordings` | Recording library |
| `/events` | Motion timeline |
| `/settings` | Settings (admin) |
| `/users` | User management (admin) |
| `/logs` | Application logs and audit trail (admin) |
| `/system` | System, network, QR and cleanup (admin) |
| `/healthz` | Unauthenticated health probe |

HTML pages require the session cookie and redirect to `/login` when anonymous.

## Client examples

### Python: list recordings

```python
import httpx

with httpx.Client(base_url="http://127.0.0.1:8080") as client:
    login = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "secret1234"},
    )
    login.raise_for_status()
    token = login.json()["csrf_token"]
    recordings = client.get("/api/recordings", params={"page": 1, "page_size": 5})
    print(recordings.json()["items"])
```

### JavaScript: connect to live view

```js
const ws = new WebSocket(`${location.origin.replace("http", "ws")}/ws/live?profile=hi&audio=true`);
ws.binaryType = "arraybuffer";
ws.onmessage = (event) => {
  if (typeof event.data === "string") {
    console.log(JSON.parse(event.data));
    return;
  }
  const view = new DataView(event.data);
  const kind = String.fromCharCode(view.getUint8(0));
  if (kind === "V") {
    const cameraIndex = view.getUint8(1);
    const timestamp = view.getFloat64(2);
    const frameId = view.getBigUint64(10);
    const jpeg = new Blob([new Uint8Array(event.data, 18)], { type: "image/jpeg" });
    // cameraIndex 0 = primary, 1 = secondary; draw and schedule per feed
  }
});
```

Browsers limit simultaneous WebSocket connections per host; keep one live view
open per tab. The dashboard stops the socket when the page is hidden and
reconnects when it becomes visible.

## Versioning and compatibility

The API is version 1 and has been stable since the 1.0.0 release; 1.1.0 added
the dual-camera fields and the camera byte in video frames. 1.2.0 added camera
discovery (`/api/camera/devices`), the `auto_fallback` camera setting, online
update checks (`/api/system/updates`) and the `system.update_check_*` settings.
Breaking changes will increment the application version. The WebSocket binary
layout is fixed by `V:B>dQ` / `>dI`; check the `hello.protocol` fields rather
than assuming a future layout.

The server does not implement CORS. Browser clients must be served from the
same origin. Native clients can call the API directly but must handle cookies
and CSRF explicitly.

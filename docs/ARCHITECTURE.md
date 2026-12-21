# Architecture

Lycandrone Server is a single-process Python application: FastAPI/uvicorn
serves the dashboard and API, while background threads capture media, write
recordings, run retention, send alerts and update DDNS. SQLite stores metadata;
media files stay on local disk.

## High-level view

```text
                      ┌────────────────────────────────────────────┐
 Browser ── HTTP ────►│ FastAPI + middleware + routers             │
   │  (dashboard)     │  auth, settings, recordings, events,       │
   │                  │  users, logs, system                      │
   │                  └───────┬───────────────────────┬────────────┘
   │                          │                       │
   └── WebSocket /ws/live ───►│  LiveHub              │  SQLite (WAL)
       MJPEG fallback         │  fan-out per viewer   │  users, sessions,
                              │                       │  settings, media
                              │                       │  metadata, audit
                              ▼                       ▼
                       CameraManager (primary) ──► Recorder ──► ffmpeg → MP4
                       (OpenCV thread)             (writer +    (H.264/AAC)
                              │                       finalizer)
                              ├──► MotionDetector ──► MotionEvent
                              ├──► AudioManager ─────► PCM + WAV sidecar
                              └──► snapshots

                       CameraManager (secondary, optional) ──► LiveHub
                       (OpenCV thread, live view + snapshots only)

 Background: RetentionService, AlertService, DdnsService, SystemMonitor,
             session/login housekeeping
```

## Processes and threads

| Thread / task | Responsibility |
| --- | --- |
| uvicorn event loop | HTTP, WebSocket senders, lifespan, housekeeping task |
| `camera-capture` | Opens the primary device, reads frames, JPEG-encodes profiles, runs motion detection, publishes to the hub and recorder |
| `camera-capture` (secondary) | Opens the optional second device, encodes live/snapshot profiles and publishes to the hub only |
| `recording-writer` | Consumes a bounded queue and writes raw frames to ffmpeg/OpenCV |
| `recording-finalizer` | Closes temp files, muxes audio, moves the MP4 into place, updates the DB |
| `audio-*` (sounddevice callback) | Captures 16 kHz mono PCM, publishes packets and feeds recorder sinks |
| `retention` | Age/quota/low-disk cleanup every 30 minutes |
| `ddns` | Public-IP check and provider update |
| `motion-alert` (one per dispatch) | Sends Telegram/email without blocking capture |
| `public-ip` | Async DNS/HTTP lookup helper |
| `housekeeping` (asyncio) | Expired sessions and login attempts every 10 minutes |

Threads share `AppServices`, which is attached to `app.state.services`. Shared
mutable state is protected by locks; database sessions are short-lived and
created per operation. SQLite runs in WAL mode with a 5-second busy timeout and
foreign keys enabled.

## Startup and shutdown

The lifespan in `backend/app/main.py`:

1. Creates the SQLite schema if needed.
2. Loads/creates runtime settings.
3. Initializes security and creates a setup token if no users exist.
4. Constructs the services (database, settings, security, audio, recorder pool,
   cameras, retention, hub, alerts, DDNS, system monitor).
5. Subscribes to settings changes and attaches each camera to its own recorder
   in the pool and to the hub; audio is published to the hub.
6. Starts the recorders, retention, audio, every enabled camera, DDNS and a
   public-IP refresh.
7. Starts the periodic housekeeping task.

Shutdown reverses the order: stop DDNS, cameras, recorders (finalizing open
files), retention, audio, alerts and the hub, then dispose of the database.
`SIGINT`/`SIGTERM` and the Windows service stop path both trigger the lifespan
shutdown.

## Media pipeline

### Camera and live view

`CameraManager` opens a `cv2.VideoCapture` (DirectShow/MSMF on Windows) or uses
the built-in simulator. The primary instance is wired to the recorder, motion
detector and audio; the optional secondary instance is wired to the live hub
only. For each frame a manager:

1. Crops odd dimensions to even values (H.264 requirement).
2. Stores the latest frame for snapshots.
3. Runs motion detection at most 10 times per second (primary only in practice).
4. Encodes high and low JPEG profiles at their configured rates.
5. Calls `Recorder.process(...)` (primary only) and `LiveHub.publish_video(...)`.

Each `StreamFrame` carries a `camera_id` and `camera_index`. `LiveHub` keeps one
queue per camera per WebSocket viewer. Video queues have capacity 1; older
frames are dropped rather than queued, which keeps latency low. Audio queues
hold up to 64 small packets. Send tasks serialize writes per client with an
`asyncio.Lock` and time out at 10 seconds. Binary video frames prefix a camera
byte (`0` = primary, `1` = secondary) before the timestamp and frame id, so one
WebSocket carries both feeds.

### Recording

The recorder is a state machine driven by camera frames:

- **continuous:** opens a session at startup, closes/restarts at segment
  boundaries.
- **motion:** opens a session on a trigger, keeps it while motion is active,
  closes after `post_roll_seconds`; cooldown suppresses rapid events.
- **off:** creates motion events and snapshots but no video session.

Frames are copied into a 32-slot queue. The writer thread feeds ffmpeg's stdin
as raw BGR24 and the finalizer muxes the WAV sidecar into AAC. Temporary files
live under `<data_dir>/temp/recording`; finished files move to
`recordings/<date>/`. Metadata rows move through `recording` → `processing` →
`ready` or `failed`.

### Audio and synchronization

`AudioManager` uses `sounddevice` with a callback. Packets are 16 kHz mono
PCM16. Live packets are published with `time.monotonic()` timestamps; the browser
aligns them with video using the `hello` clock estimate. Recording writes a WAV
sidecar; the finalizer uses `-shortest` so a late/early audio stream cannot
extend the video.

## Data model

Schema source: `database/schema.sql`; ORM: `backend/app/models.py`.

| Table | Contents |
| --- | --- |
| `users` | Username, bcrypt hash, role (`admin`/`viewer`), active flag, timestamps |
| `sessions` | Token hash, CSRF token, user, expiry, last seen, IP, user agent |
| `settings` | Key/value JSON; `runtime` holds validated `RuntimeSettings` |
| `recordings` | Start/end, relative path, thumbnail, duration, size, mode, audio flag, status, camera, error |
| `motion_events` | Occurred/ended, area percent, snapshot, linked recording, camera, alert flag, details JSON |
| `login_attempts` | IP, username, success, time; drives lockout and is pruned after 30 days |
| `audit_logs` | Time, user/username, IP, action, detail |

Indexes cover common filters: recording start/status, event time and recording,
session expiry, login IP/time and audit time/action.

All timestamps are stored as naive UTC. `utils.utcnow()` creates them and
`utils.iso_utc()` serializes with `Z`; the browser formats local time.

## Configuration flow

`load_startup_config()` reads JSON, applies `LAPTOP_CCTV_*` environment
overrides, validates with Pydantic and derives `AppPaths`. `SettingsStore`
loads the `runtime` row, merges defaults for newly added fields, validates and
caches a deep copy. Listeners are notified after a successful update:

```text
PUT /api/settings
  → SettingsStore.update (validate + persist)
  → listener: every camera reconfigures, recorder pool configures,
              audio.configure, ddns.reconfigure
```

Startup-only values (bind address, port, TLS, data directory, proxy trust,
public URL, allowed hosts) are not hot-reloadable; they require a restart.

## Security architecture

HTTP middleware enforces the IP allow-list, same-origin checks, body size limit
and security headers, and attaches the session context to `request.state`.
Route dependencies add authentication, admin role and CSRF checks. The
WebSocket handshake repeats the IP/origin/session checks because it bypasses the
HTTP route dependencies.

Passwords are pre-hashed with SHA-256 and stored with bcrypt. Session tokens are
random and only their SHA-256 hashes are stored. CSRF tokens are per-session and
compared in constant time. See [SECURITY.md](SECURITY.md).

## Frontend

Server-rendered Jinja2 shells (`frontend/templates`) load vendored Bootstrap 5,
Bootstrap Icons and local ES modules from `frontend/static`. The dashboard uses:

- `common.js` for API fetch, CSRF, toasts, modals and formatting.
- `live.js` for the WebSocket client, jitter buffer, audio scheduling and
  reconnect logic.
- Page-specific modules for recordings, events, settings, users, logs and
  system.

The CSP forbids inline scripts and external script origins. Styles may be inline
because Bootstrap and small dynamic styles rely on it. Media is served from the
same origin with `no-store`.

## Design decisions

- **One recorded camera, optional live camera.** The primary `CameraManager`
  drives recording, motion detection, alerts and audio. A second
  `CameraManager` can run simultaneously for live view and snapshots, sharing
  the same WebSocket. Both cameras must use different sources. Recording the
  secondary feed would require a second `Recorder` and separate storage policy.
- **SQLite.** Zero-administration, suitable for one laptop and a few viewers.
  WAL allows readers during writes. It is not a clustered database.
- **Database-backed sessions.** Allows immediate revocation on logout, password
  change, deactivation and role change, and works for WebSocket auth.
- **WebSocket A/V instead of HLS.** Lower latency on a LAN and no segmenter
  process. MJPEG remains a fallback for `<img>` consumers.
- **ffmpeg via imageio.** Guarantees H.264/AAC on a fresh Windows machine
  without requiring a system install. OpenCV is a fallback, not the primary
  encoder.
- **In-process uvicorn under the SCM.** One process to stop and one log stream;
  no external process supervisor. The tradeoff is that a hard crash takes the
  service down until the SCM recovery action restarts it.
- **Validated JSON settings.** Easier to extend than dozens of columns, while
  Pydantic keeps ranges and cross-field rules consistent.

## Extension points

- **New camera source:** extend `parse_camera_source()` and
  `CameraManager._open_capture()`.
- **New alert channel:** add settings, implement a sender in `AlertService`, and
  call it from `_deliver`.
- **New DDNS provider:** add a literal to `DdnsSettings` and a branch in
  `_call_provider`.
- **New API route:** create a router in `backend/app/routers`, include it in
  `main.py`, and use the existing auth/CSRF dependencies.
- **More cameras / per-camera recording:** extend the dual-camera wiring with a
  camera registry keyed by name, one `CameraManager` per source and, if
  needed, one `Recorder` per camera with per-camera storage policies.
- **ONVIF:** `backend/app/onvif.py` speaks WS-Discovery plus the media service
  (GetProfiles/GetStreamUri) with WS-Security or HTTP digest auth. The resolved
  RTSP URI feeds the normal `IPCameraSource`; `onvif_config` lets a camera
  re-resolve its profile at open time. PTZ is not exposed in the UI.

## Operational limits

- One process and one SQLite writer at a time. Do not run two instances against
  the same database/data directory.
- Camera and microphone access from a Windows service depends on the driver and
  Session 0; see [SERVICE.md](SERVICE.md).
- Video is encoded in software (libx264 `veryfast`). A very old CPU may not
  sustain 1080p at 25 fps with multiple viewers; lower resolution/FPS.
- Disk, snapshots and logs are outside the recording quota; monitor free space.
- The app does not implement a message queue, distributed locking or HA.

## Source layout

```text
backend/app/
├─ main.py            App factory, lifespan, middleware
├─ config.py          Startup config and paths
├─ database.py        Engine, schema creation, audit helper
├─ models.py          SQLAlchemy models
├─ state.py           AppServices container
├─ security.py        Sessions, CSRF, IP allow-list, password policy
├─ settings_store.py  Runtime settings schema, masking, persistence
├─ camera.py          Capture, JPEG profiles, motion loop
├─ motion.py          Frame differencing and event hysteresis
├─ audio.py           sounddevice capture, PCM packets, WAV sinks
├─ recording.py       Writer, finalizer, motion/continuous state machine
├─ streaming.py       WebSocket A/V, MJPEG, snapshots
├─ retention.py       Age/quota/low-disk cleanup
├─ alerts.py          Telegram and SMTP delivery
├─ ddns.py            DuckDNS/No-IP/custom updater
├─ system.py          Monitoring, public IP, network URLs, QR
├─ utils.py           Time, logging, paths, ffmpeg, formatting
└─ routers/           HTTP endpoints and page routes
```

See [API.md](API.md) for the external contract and
[CONFIGURATION.md](CONFIGURATION.md) for every setting.

# Lycandrone Server

Turn a Windows 10/11 laptop with a built-in or USB webcam into a private,
always-on CCTV camera and AI guard for your pets and home. Lycandrone Server
provides a low-latency live view with synchronized audio, local recording,
motion alerts, an on-device guard that knows your pets, a responsive web
dashboard, and a Windows service that starts at boot without a signed-in user.

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Windows](https://img.shields.io/badge/Windows-10%20%2F%2011-0078D4?logo=windows&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)
[![Download installer](https://img.shields.io/badge/Download-Windows%20EXE-2ea44f?logo=github)](https://github.com/kjunesh/LaptopCCTV/releases/latest)

> **Status:** Version 3.0.0. Multi-camera support (up to four local, IP/RTSP and virtual cameras), camera groups/profiles, scheduling and automation, cloud backup (S3/FTP/WebDAV), webhook integrations, and a first-run multi-camera setup wizard. An optional [Lycan Guard](#lycan-guard-ai-and-messaging) extension adds on-device AI monitoring, subject identity and messaging. The application, dashboard, logo-themed UI, recording pipeline, WebSocket A/V, camera discovery, USB auto-fallback, online update checks, Windows service host and installer sources are included. The camera pipeline was validated with the built-in simulator, a real microphone and two physical cameras; validate webcam access on your target laptop, especially when running as a Windows service (see [Session 0](#known-limitations)).

## Lycan Guard AI and messaging

The dashboard includes a **Lycan Guard** tab. When a Lycan installation runs on
the same host, it becomes an autonomous guard for the cameras: it watches the
feeds, listens to the audio, checks the host, and reports what needs attention.
The guard is a separate application; this repository provides the dashboard,
the proxy API and the alert delivery.

### AI capabilities

| Capability | What it does |
| --- | --- |
| **GuardVision frame analysis** | A local vision-language model (SmolVLM2 500M by default) inspects snapshots on movement and on a slow patrol, then returns a structured `[ALERT]` with priority, category, camera, location and observation. Replies are validated deterministically; a frame with nothing notable is dropped instead of turned into an alert, and the timestamp always comes from the server clock. |
| **Subject identity** | A lightweight MediaPipe image embedder compares snapshots with enrolled reference photos, so the guard knows which husky or known person is in frame and uses their names. |
| **Dog and person memory** | Enrolled subjects (name, colour, description, references) are persisted in the guard trigger file and anchor every AI prompt, which stops a small model from inventing extra dogs. |
| **Howl and bark detection** | The live 16 kHz audio stream is classified on-device with MediaPipe YAMNet; configured dog vocalisations (howl, bark, yip) raise an audio alert. |
| **Location tracking** | Camera snapshots are polled to keep a present/away state per subject; new sightings and disappearances become alerts. |
| **Host health checks** | CPU, RAM, disk, network, camera health, recording, alert counters and storage are read from this app's own APIs, with configurable thresholds. |
| **Local phrasing** | A small local LLM turns raw findings into one short alert. If the model is busy, deterministic text is used instead. |

Everything runs on the machine: frames, audio and text are not uploaded to a
cloud AI service. Inference is CPU-only and sized for a 4 GB host; the vision
model starts on demand and stops after an idle timeout.

### Messaging

Guard alerts and camera motion alerts share one delivery service:

- **WhatsApp webhook** – a signed JSON event
  (`X-Lycandrone-Signature: sha256=<hmac>`) with the message, dashboard link and
  optional base64 snapshot is POSTed to your automation endpoint (n8n, Home
  Assistant, make.com) or a local bridge that sends from your own WhatsApp
  account.
- **Telegram** – bot message or photo to a chat, group or channel.
- **Email** – SMTP with STARTTLS, SSL or none, with an optional inline snapshot.
- **Local speech** – the guard can speak alerts through the host speakers.
- **Guard chat** – the Lycan Guard tab has a chat box that answers from the
  current guard state.

Delivery is asynchronous, shares one alert cooldown (Critical alerts bypass
it), and WhatsApp webhook posts retry once on transient errors (connection
drops, timeouts, HTTP 408/425/429/5xx) so a bridge reconnect does not lose the
alert. Configure channels in **Settings → Alerts** and use **Send test** to
verify each one.

### Dashboard integration

The dashboard proxies the guard's loopback-only control API on
`127.0.0.1:8090`: `GET /api/guard/status|log|system|triggers|report` and
`POST /api/guard/command|chat|enroll|identify|train|subject|cameras|alert`.
Mutating calls require the admin role and a CSRF token. Guard alerts are
written to `lycan-guard.log` in `<data_dir>\logs`, so they appear in the
**Logs** page next to `app.log`.

Deploying the guard on another laptop (models, Python environment, scheduled
tasks and the WhatsApp bridge) is covered in
[docs/INSTALL-GUARD.md](docs/INSTALL-GUARD.md). `scripts/package-guard.ps1`
builds a ready-to-copy bundle from a working installation, and
`scripts/guard/setup-guard.ps1` installs it on the target machine.

## Download installer

The Windows installer is published as a **GitHub Release asset**, not as a file
in this repository (`dist/` is intentionally gitignored because the offline
bundle is ~211 MB). To install:

- **[Download Lycandrone-Server-Setup-3.0.0.exe](https://github.com/kjunesh/LaptopCCTV/releases/download/v3.0.0/Lycandrone-Server-Setup-3.0.0.exe)**
- [Browse all releases](https://github.com/kjunesh/LaptopCCTV/releases/latest)

SHA-256: `014FE73B01D4D112947C744521514247644BB29509D4F5DAB6E0891E99DC8566`

## Features

- **Live view** – timestamped JPEG frames over WebSocket with a jitter buffer,
  optional 16 kHz PCM audio, profile switching (`hi` / `lo`) and an MJPEG
  fallback for external players. Up to four cameras share one WebSocket
  connection and are laid out automatically in the live grid.
- **Multi-camera** – use built-in, USB and network cameras together, up to
  four in total. Each enabled camera records, raises motion events and appears
  in Live view; live audio and talkback stay with the primary camera.
- **Lycan Guard AI** – optional on-device guard with vision-language frame
  analysis, subject identity, howl detection, location tracking, host checks
  and a guard chat. See [Lycan Guard AI and messaging](#lycan-guard-ai-and-messaging).
- **Camera discovery** – a **Detect cameras** button lists built-in and USB
  devices with their DirectShow source numbers. If a configured index is
  missing (for example after moving a USB camera to another port), the server
  can automatically switch to another detected camera.
- **Online access and upgrades** – the System page shows internet reachability
  and checks a configurable HTTPS release manifest for new versions and
  installer links.
- **Recording** – continuous or motion-triggered H.264/AAC MP4 files with
  post-roll, thumbnails, snapshots and event links. A daily timer can switch to
  continuous recording only during chosen hours, and the page estimates storage
  needs. Uses the bundled `imageio-ffmpeg` binary and falls back to OpenCV when
  ffmpeg is unavailable.
- **Motion detection** – adjustable sensitivity, minimum area, cooldown,
  consecutive-frame confirmation and optional saved snapshots.
- **Dashboard** – dark and light responsive Bootstrap 5 UI in the Lycandrone
  navy/orange palette, with Live View, Recordings, Motion Events, Settings,
  Users, Logs and System pages.
- **Security** – bcrypt password hashing, database-backed sessions, HttpOnly
  cookies, CSRF protection, login rate limiting, optional IP/CIDR allow-list,
  first-run setup token, security headers and TLS support.
- **Alerts** – Telegram, SMTP email and signed WhatsApp webhook notifications
  with snapshots, cooldowns, Critical-priority bypass and one retry for
  transient webhook failures.
- **Remote access** – LAN URLs, public IP discovery, QR code, DuckDNS/No-IP/
  custom DDNS and optional TLS certificates, or a private VPN such as
  Tailscale/WireGuard (including closed environments and subnet routing).
- **Monitoring** – CPU, process, memory, disk, network throughput, camera
  health, audio state, recorder queue, viewer count, uptime and storage use.
- **Windows service** – automatic startup at boot, restart-on-failure and
  install/remove/start/stop scripts.
- **Installer** – Inno Setup script with Python/dependency provisioning,
  service registration, firewall rule, shortcuts, first-run wizard launch and
  silent install support.

## Requirements

| Component | Requirement |
| --- | --- |
| Operating system | Windows 10 or Windows 11, 64-bit |
| Python | 3.12.x, 64-bit |
| RAM | 4 GB for a test run; 8 GB+ for production, 16-32 GB for four HD cameras with AI |
| Camera | Up to four built-in/USB UVC cameras (DirectShow/MSMF) and/or IP RTSP/HTTP sources |
| Microphone | Optional; any Windows capture device |
| Disk | ~1 GB for the app and dependencies, plus recording space |
| Browser | Current Chrome, Edge, Firefox or Safari |

The code is kept compatible with Python 3.12 even when a newer interpreter is
used for development. The installer targets Python 3.12 because that is the
tested runtime for the bundled dependencies.

Memory is the main constraint: 4 GB is enough for a test run, 8-16 GB is
comfortable for two or three cameras, and 16-32 GB lets four HD cameras run
with AI analysis and continuous recording. The workload scales with the number
of enabled cameras, resolution/FPS, recording mode and how often the guard
analyses frames - see [docs/HARDWARE.md](docs/HARDWARE.md#scalability).

## Quick start (development)

```powershell
cd LaptopCCTV
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend\requirements.txt

# Optional: use the built-in simulator when no webcam is available.
python backend\manage.py set-json '{"camera":{"source":"simulator"}}'

python backend\run.py
```

Open <http://127.0.0.1:8080/>. On first run the setup wizard asks for the token
stored at `config\setup_token.txt` (or the `data_dir` equivalent). Create the
administrator account, then sign in.

Useful console options:

```powershell
python backend\run.py --host 0.0.0.0 --port 8080
python backend\run.py --config config\config.json --log-level debug
python backend\run.py --print-url
```

The default camera source is `0` (the first DirectShow/MSMF camera). Change it
in **Settings → Camera**, or set `camera.source` to an RTSP/HTTP URL or
`simulator` with `backend\manage.py`. To add more feeds, enable the secondary,
Camera 3 or Camera 4 section in **Settings → Camera** and give each one a
different source index, such as the integrated webcam while a USB camera stays
primary. Up to four cameras are supported.

## Install as a Windows service

You can either download the ready-made installer from
[Releases](https://github.com/kjunesh/LaptopCCTV/releases/latest) or build it
from source:

```powershell
# From an elevated prompt after creating .venv and installing dependencies:
.\service\install_service.bat

# Or build and run the installer:
.\installer\build_installer.ps1 -Bundle
dist\Lycandrone-Server-Setup-3.0.0.exe
```

If PowerShell blocks local scripts with *"running scripts is disabled on this
system"*, use the CMD wrapper instead (it bypasses the policy only for this
build):

```bat
installer\build_installer.cmd -Bundle
```

The offline build in `dist\` includes Python 3.12.10 and all runtime wheels.
Verify it with `Get-FileHash dist\Lycandrone-Server-Setup-3.0.0.exe -Algorithm SHA256`;
the checksum is recorded in `dist\SHA256SUMS.txt`.

The installer places a new installation in `C:\Program Files\Lycandrone`, stores
data in `C:\ProgramData\LaptopCCTV`, creates the backward-compatible
`LaptopCCTV` service, opens the firewall for private networks, creates
shortcuts and opens the setup wizard. Upgrades keep the previous application
folder and all existing data. See [docs/INSTALL.md](docs/INSTALL.md) and
[installer/README.md](installer/README.md).

Silent install:

```bat
Lycandrone-Server-Setup-3.0.0.exe /SILENT /SUPPRESSMSGBOXES /NORESTART /TASKS="desktopicon,firewall"
```

## First-run checklist

1. Sign in at `http://127.0.0.1:8080/` and change the setup password if needed.
2. Open **Settings → Camera** and confirm the camera source and resolution.
3. Open **Settings → Audio** and choose the microphone. Enable recording/live
   audio only if you need it.
4. Set the recording mode (**off**, **motion** or **continuous**), segment
   length, retention period and storage cap.
5. Configure the motion sensitivity and test it with the live view.
6. Configure alert channels and use **Send test**.
7. For remote access, set up DDNS/port forwarding **or** use a VPN. HTTPS is
   strongly recommended outside a trusted LAN.
8. Check **System** for disk space, ffmpeg status and service health.

## How it works

```text
Browser (dashboard / WebSocket) ── HTTPS ── FastAPI + uvicorn
                                                │
                         ┌──────────────────────┼──────────────────────┐
                         │                      │                      │
                   CameraManager            AudioManager          Recorder
                    (OpenCV)               (sounddevice)        (ffmpeg MP4)
                         │                      │                      │
                    motion detector        live PCM              retention
                         │                      │                      │
                    MotionEvent  ────────  LiveHub  ───────────  SQLite DB
                         │                      │                      │
                    AlertService           WebSocket              media files
```

- The camera thread captures frames and publishes JPEG frames to the live hub,
  recorder and motion detector.
- Audio capture is optional. The recorder writes a WAV sidecar; the finalizer
  muxes it into the MP4 as AAC with ffmpeg.
- SQLite stores users, sessions, settings, recordings, motion events, login
  attempts and audit logs. Files stay on local disk.
- The Windows service runs the same app in-process with uvicorn, without a
  console window.
- The optional Lycan Guard runs beside the app, reads the camera API, and posts
  findings back through `/api/guard/alert`, so guard alerts use the same
  Telegram/email/WhatsApp delivery as motion alerts.

## Project layout

```text
LaptopCCTV/
├─ backend/
│  ├─ app/                 FastAPI app, camera/audio/recording, security, routers
│  ├─ run.py               Console / service entry point
│  ├─ manage.py            CLI administration
│  ├─ requirements.txt     Runtime + test dependencies
│  └─ requirements-runtime.txt
├─ frontend/
│  ├─ templates/           Jinja2 shells (login, setup, app, error)
│  └─ static/              CSS, JS, vendored Bootstrap/Icons, favicon
├─ database/               SQLite database (runtime) + schema.sql
├─ recordings/             Recorded MP4 files (runtime)
├─ snapshots/              Motion snapshots (runtime)
├─ logs/                   Rotating application logs (runtime)
├─ service/                Windows service host + service batch files
├─ installer/              Inno Setup script, build helper, post-install scripts
├─ config/                 config.json (runtime) + config.json.example
├─ docs/                   Installation, configuration, security, API, service docs
└─ tests/                  pytest unit and API integration tests
```

Paths are derived from `data_dir` in `config/config.json`, so production can
keep code under Program Files and data under ProgramData. `recording.directory`
must be a relative path under the data directory; media serving and deletion
remain inside that root.

## Configuration

Startup-only values live in `config/config.json`:

```json
{
  "host": "0.0.0.0",
  "port": 8080,
  "data_dir": "C:\\ProgramData\\LaptopCCTV",
  "log_level": "INFO",
  "trust_proxy": false,
  "public_url": "",
  "allowed_hosts": ["*"],
  "tls": { "enabled": false, "certfile": "", "keyfile": "" }
}
```

Everything else is validated JSON in SQLite and managed from **Settings**:
camera resolution/fps/JPEG quality, audio device, recording mode/retention,
motion sensitivity, IP allow-list, session lifetime, Telegram/email/WhatsApp
alerts and DDNS. See [docs/CONFIGURATION.md](docs/CONFIGURATION.md) for every field.

Environment overrides use the `LAPTOP_CCTV_` prefix: `HOST`, `PORT`, `DATA_DIR`,
`DATABASE_URL`, `LOG_LEVEL`, `PUBLIC_URL`, `TRUST_PROXY`, `TLS_ENABLED`,
`TLS_CERT`, `TLS_KEY` and `ALLOWED_HOSTS`.

## Security

- Change the default ports/passwords and use HTTPS for any non-LAN access.
- Keep the setup token private; it is deleted after the first administrator is
  created.
- Restrict **Settings → Security → IP allow-list** to trusted LAN ranges when
  possible. Loopback is always allowed for recovery.
- Use a VPN (WireGuard/Tailscale) instead of exposing the service directly to
  the internet when you can.
- Back up `C:\ProgramData\LaptopCCTV` (database + recordings + snapshots) before
  upgrades. See [docs/SECURITY.md](docs/SECURITY.md) and
  [docs/REMOTE_ACCESS.md](docs/REMOTE_ACCESS.md).

## CLI administration

```powershell
python backend\manage.py info
python backend\manage.py setup-token
python backend\manage.py create-user admin --role admin
python backend\manage.py reset-password admin
python backend\manage.py set-json '{"camera":{"source":"1"}}'
python backend\manage.py cleanup
```

## Testing

```powershell
# Unit + API integration tests (temporary data dir and simulator)
.\.venv\Scripts\python.exe -m pytest -q

# End-to-end smoke tests against a running server
.\.venv\Scripts\python.exe backend\run.py --host 127.0.0.1 --port 8099 --no-access-log
.\.venv\Scripts\python.exe scripts\smoke_test.py http://127.0.0.1:8099
.\.venv\Scripts\python.exe scripts\ws_smoke.py http://127.0.0.1:8099
```

The smoke tests create a `smokeadmin` account on a fresh database. Use them only
on a disposable test instance.

## API

Interactive OpenAPI docs are disabled by default. Start with
`LAPTOP_CCTV_DOCS=1` to expose `/api/docs`, or read
[docs/API.md](docs/API.md) for the endpoint list and WebSocket protocol.

## Known limitations

- **Session 0 camera access:** Windows services run in Session 0, which does
  not have the interactive desktop. Some webcam/microphone drivers still work;
  others do not. If your hardware is session-bound, run the console version
  while logged in, or install the service under a dedicated account with the
  right privileges. This is a Windows/driver limitation, not an application
  bug. See [docs/SERVICE.md](docs/SERVICE.md).
- **Physical hardware:** the end-to-end pipeline was validated with the
  simulator and a real microphone on the build machine. Test your exact webcam,
  USB bandwidth and driver before relying on it for security.
- **HTTPS certificates:** the app serves a certificate you provide. It does not
  automatically obtain Let's Encrypt certificates. Use a reverse proxy or
  `win-acme` if you need automatic renewal.
- **Multi-camera recording:** up to four cameras are supported. Every enabled
  camera records, detects motion and raises alerts with its own pipeline;
  live audio and talkback stay with the primary camera. All cameras must use
  different sources and share the laptop's USB/CPU budget.
- **ONVIF:** network cameras can be discovered and added with ONVIF
  (WS-Discovery, media profiles and RTSP stream URIs). PTZ control is not
  exposed in the dashboard.

## Documentation

- [Installation](docs/INSTALL.md)
- [Configuration](docs/CONFIGURATION.md)
- [Windows service](docs/SERVICE.md)
- [Security](docs/SECURITY.md)
- [Remote access, DDNS and HTTPS](docs/REMOTE_ACCESS.md)
- [Recording and retention](docs/RECORDING.md)
- [Alerts](docs/ALERTS.md)
- [Installing Lycan Guard and WhatsApp alerts](docs/INSTALL-GUARD.md)
- [API and WebSocket protocol](docs/API.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Hardware notes](docs/HARDWARE.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)

## Version

Lycandrone Server 3.0.0 · built for Windows 10/11 · Python 3.12.

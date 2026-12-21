# Troubleshooting

Start with the logs and the health endpoints. Most problems are configuration,
camera access, firewall or disk space, not application crashes.

## First checks

```powershell
# Is the process/service running?
sc.exe query LaptopCCTV
Get-Process python -ErrorAction SilentlyContinue

# Is HTTP alive?
Invoke-WebRequest http://127.0.0.1:8080/healthz -UseBasicParsing

# Recent application log
Get-Content C:\ProgramData\LaptopCCTV\logs\app.log -Tail 80

# Service-host log (installer layout)
Get-Content "C:\Program Files\Lycandrone\logs\service.log" -Tail 80

# Is the port listening?
netstat -ano | findstr :8080
```

Use **Logs → Application** in the dashboard for a tail and **Logs → Audit** for
who changed what. Set `LAPTOP_CCTV_LOG_LEVEL=DEBUG` (or `log_level` in
`config\config.json`) and restart for verbose logs. Return it to `INFO`
afterward; DEBUG logs grow quickly.

## Setup and login

| Symptom | Cause / fix |
| --- | --- |
| `/setup` says setup is complete | At least one user exists. Go to `/login`. |
| `Invalid setup token` | Token file was regenerated or mistyped. Read `<data_dir>\config\setup_token.txt`; if missing and no users exist, restart the service to regenerate it. |
| Token file missing after setup | Expected; it is deleted after the first administrator is created. |
| Forgot the admin password | Run `python backend\manage.py reset-password admin` from an elevated prompt in the install directory. |
| No users and no token | Stop the service, delete `config\setup_token.txt` if present, start again. The lifespan creates a new token. |
| `429 Too Many Requests` | Login lockout. Wait `Retry-After` seconds (default 15 minutes) or restart after clearing `login_attempts` if you must. |
| Login succeeds but immediately returns to login | Cookie blocked or wrong scheme/host. Use the exact URL, allow cookies, and check `public_url`/HTTPS. |
| `403 Access denied: your IP ...` | IP allow-list blocks you. Edit the setting from the laptop (loopback is always allowed) or update the `security.ip_whitelist` row directly. |
| `403 Invalid or missing CSRF token` | Custom client did not send `X-CSRF-Token`. Fetch it from `/api/auth/session` after login. |
| `403 Cross-origin request rejected` | `Origin` does not match `Host`/`public_url`. Access the app through the configured URL or fix `public_url`/`trust_proxy`. |

Reset a password:

```powershell
cd "C:\Program Files\Lycandrone"
.\.venv\Scripts\python.exe backend\manage.py reset-password admin
```

The CLI prompts for the new password and enforces the policy. It works while
the service is running (SQLite WAL allows it) but restarting afterward is
cleanest.

## Service problems

| Symptom | Cause / fix |
| --- | --- |
| `Access is denied` installing | Run the prompt as Administrator. |
| Service not installed | Check the output of `install_service.bat`; `sc.exe query LaptopCCTV` should exist. |
| Starts then stops | Read `service.log` and `app.log`. Common causes: invalid config JSON, port in use, missing `.venv`, TLS file missing. |
| `pywin32` missing | `.\venv\Scripts\pip install pywin32`; run `python -m pywin32_postinstall -install` if the service helper is not registered. |
| Service cannot find `config.json` | Set the `LAPTOP_CCTV_CONFIG` system environment variable to the absolute path and restart the service. |
| Service uses the wrong data | Check `data_dir` in the config the service actually reads; use **Settings → System** to see the loaded config path. |
| Camera works in console, not service | Session 0/driver limitation. See [SERVICE.md](SERVICE.md#service-account-and-session-0). |
| Stop hangs in `STOP_PENDING` | A recording finalizer or camera thread is blocked. Wait for ffmpeg; check logs; reboot if needed. |
| Service restarts repeatedly | SCM recovery is working. Find the fatal error in the Event Log/app log before it loops. |

Run the service host in the console for direct errors:

```powershell
.\.venv\Scripts\python.exe service\laptopcctv_service.py debug
```

## Camera

| Symptom | Check |
| --- | --- |
| `Camera starting` forever | Another app owns the camera; wrong source/backend. Close Camera/Teams/Zoom, try `backend: dshow` then `msmf`. |
| `Camera stopped returning frames` | USB/power/driver problem. Check cable/port, disable USB selective suspend, try MJPG. |
| `online: false`, `frames_read: 0` | Device not opened. Check the exact error in the log and `camera.source`. |
| Works, then reconnects often | USB bandwidth/power or driver reset. Use a rear USB 3 port and a powered hub; lower resolution/FPS. |
| Simulator works, camera does not | Hardware/driver issue, not the app. Test the Windows Camera app. |
| Green/pink/garbled image | Try `fourcc: YUY2` or `MJPG`, another backend, or a driver update. |
| 1080p falls back to 640×480 | The driver does not support the requested mode. Check the actual resolution in **System**. |
| Camera inaccessible from LAN but live view works locally | Firewall/port, not camera. See [LAN access](#lan-access). |

Switch to the simulator to isolate the app from hardware:

```powershell
.\.venv\Scripts\python.exe backend\manage.py set-json '{"camera":{"source":"simulator"}}'
```

Switch back with `{"camera":{"source":"0"}}`. Changes apply without a restart.

## Audio

| Symptom | Check |
| --- | --- |
| No audio device | `python -m sounddevice`; set `audio.device` to a listed name/index; check Windows microphone privacy. |
| Device busy | Close other apps; disable exclusive-mode control. |
| Live audio silent | `audio.enabled` and `audio.live_enabled`; browser tab not muted; click the page once (autoplay policy). |
| Recording has no audio | `audio.record`, `has_audio` on the recording, device access for the service, log for mux errors. |
| Audio out of sync | Device clock drift or overloaded CPU. Lower FPS/resolution; use a stable USB microphone. |
| Crackling/clipping | Reduce Windows input level or `gain_db`; avoid peak > 0 dBFS. |
| Service has no mic | Session 0/driver limitation. Test console mode; see service docs. |

The live player schedules audio and video against a shared timeline. If audio is
consistently early/late, report the browser and whether it happens in the
recording too; file sync and browser sync are separate paths.

## Live view

| Symptom | Check |
| --- | --- |
| Page loads, video stays black | Camera offline, WebSocket blocked, or CSP/proxy issue. Check browser console and `/api/status`. |
| WebSocket closes `4401` | Session expired; sign in again. |
| WebSocket closes `4403` | IP allow-list or origin mismatch. Check the URL and `public_url`. |
| Connects then disconnects repeatedly | Proxy idle timeout, Wi-Fi drop, or server restart. Increase proxy read timeout; use wired Ethernet. |
| Video freezes but stats continue | Client cannot decode fast enough; use the low profile or close other tabs. |
| High latency | Lower `stream_fps`, `jpeg_quality`, resolution, or use `profile=lo`. The hub drops stale frames by design. |
| MJPEG works, WebSocket does not | Proxy does not forward Upgrade headers, or a corporate proxy blocks WebSockets. |
| Audio missing in live view | Browser autoplay policy or muted tab; click the page and unmute. |

Open the browser developer tools:

- **Console:** CSP violations, JavaScript errors.
- **Network → WS:** close code and frames.
- **Network → Media:** MP4 range requests and MIME type.
- **Application → Cookies:** `laptopcctv_session`, `HttpOnly`, `Secure` when
  HTTPS.

## Recordings

| Symptom | Check |
| --- | --- |
| No files in motion mode | Events exist? Motion enabled? Sensitivity/min area? Recording mode is `motion`, not `off`. |
| Files are 0 bytes or `failed` | Encoder error, disk full, temp directory permissions. Check `app.log` and `error` field. |
| Newest row stuck `processing` | Finalizer busy or ffmpeg hung. Wait; check disk and CPU. Stale rows are failed after six hours. |
| Cannot delete | Active/processing rows return `409`; stop recording or wait. |
| No thumbnail | Snapshot save failed or the file was removed; recording still plays. |
| Video plays, no audio | Recording was made with audio disabled or mux failed. Check `has_audio`; older files are not remuxed. |
| Browser cannot play, VLC can | Codec/container from the OpenCV fallback (MP4V/MJPEG). Install ffmpeg or download the file. |
| Disk fills | Lower `retention_days`/`max_storage_gb`, switch to motion mode, check non-recording data. |
| Retention deletes recent files | Quota/low-disk rule. Increase the quota or free space; check the log summary. |
| Timestamps look wrong | Filenames use local time, DB/API use UTC, browser renders local time. Check the Windows time zone. |

Verify a file outside the app:

```powershell
$ff = .\.venv\Scripts\python.exe -c "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())"
& $ff -hide_banner -i "C:\ProgramData\LaptopCCTV\recordings\2026-11-02\example.mp4"
```

Expected: one H.264 video stream and, when enabled, one AAC audio stream.

## Alerts

See [ALERTS.md](ALERTS.md#troubleshooting). Quick checks:

- **System → Alerts** shows enabled channels, sent/failed counts and last error.
- **Send test** bypasses motion and the cooldown.
- Telegram: bot started, correct chat ID, token not revoked.
- Email: app password, port/security, `from` allowed by the provider, spam
  folder.
- `public_url` must be reachable from the device reading the alert.

## LAN access

1. Confirm the laptop and client are on the same subnet/VLAN.
2. On the laptop: `ipconfig` → IPv4 address. Try
   `http://<that-ip>:8080/healthz` from the client.
3. Check the Windows network profile is **Private** or **Domain**; the installer
   firewall rule does not open the Public profile.
4. Check the firewall rule:

   ```powershell
   Get-NetFirewallRule -DisplayName "Lycandrone Server*" | Format-List
   Get-NetFirewallPortFilter -AssociatedNetFirewallRule (Get-NetFirewallRule -DisplayName "Lycandrone Server*")
   ```

5. Confirm `host` is `0.0.0.0` (not `127.0.0.1`).
6. Temporarily disable a third-party firewall/VPN split tunnel to isolate.
7. If the port changed, add a rule for the new port or re-run the installer.

## Remote access

| Symptom | Check |
| --- | --- |
| LAN works, WAN does not | Port forward, ISP CGNAT, public IP, firewall Public profile. |
| Public IP differs from router WAN IP | CGNAT; port forwarding cannot work. Use a VPN/tunnel. |
| DDNS not updating | Provider credentials, domain, outbound HTTPS, **Update now** error. |
| `400 Bad Request` from a proxy | `allowed_hosts` missing the external hostname. |
| Login redirects to HTTP or wrong host | `public_url`/proxy headers; set `trust_proxy` only behind your proxy. |
| Video works locally, not remotely | Upload bandwidth, proxy WebSocket/buffering, low profile needed. |
| Certificate warning | Self-signed cert or hostname mismatch; use a trusted certificate. |
| Session cookie not sent | HTTPS page with a `Secure` cookie but mixed content, or wrong `public_url`. |

See [REMOTE_ACCESS.md](REMOTE_ACCESS.md) for configuration.

## Performance

| Symptom | Fix |
| --- | --- |
| High CPU | Lower resolution/FPS, use MJPG, lower `stream_fps`, record at 12 fps, use motion mode. |
| High memory | Check for a camera/recording queue backlog; restart the service. A slow memory growth is a bug; capture `/api/status` and logs. |
| Disk at 100% | Free space, lower quota/retention, move recordings to another disk. |
| Stream lags more over time | Client/network cannot keep up; use `lo`, wired Ethernet, or fewer viewers. |
| Alert delays | Provider latency and cooldown; check `cooldown_seconds`. |
| System unresponsive | Thermal throttling, failing disk, or antivirus scanning recordings. Exclude the data directory from real-time scanning if policy allows. |

The dashboard **System** page reports process CPU and RSS. Process CPU is
relative to one core; 100% means one full core. The app primes the psutil
process handle at startup so the first reading is meaningful.

## Database

| Symptom | Fix |
| --- | --- |
| `database is locked` | Another process is writing (second instance, backup tool). Ensure only one app instance; WAL has a 5 s busy timeout. |
| Corrupt/malformed database | Restore from backup. Do not copy only the `.db` while WAL is active. |
| Schema missing after upgrade | Start the app once; `create_schema()` creates missing tables. This release does not migrate changed columns. |
| Need a factory reset | Stop the service, back up, then remove the database and media (see below). |
| Need settings defaults only | Delete the `runtime` row from `settings` and restart. |

Safe copy while running:

```powershell
sqlite3 C:\ProgramData\LaptopCCTV\database\laptop_cctv.db ".backup 'D:\backup\laptop_cctv.db'"
```

Factory reset (destructive, all users/recordings/events/settings are lost):

```powershell
.\service\stop_service.bat
Move-Item C:\ProgramData\LaptopCCTV C:\ProgramData\LaptopCCTV.backup-$(Get-Date -Format yyyyMMdd)
New-Item -ItemType Directory C:\ProgramData\LaptopCCTV
.\service\start_service.bat
```

The setup token is recreated because there are no users. Keep the backup until
you confirm the new installation works.

## Logs and diagnostics

- `logs\app.log` — application, camera, audio, recorder, alerts, DDNS. Rotates
  at 10 MB, keeps 5 backups.
- `logs\service.log` — service host start/stop/fatal errors (install dir).
- Windows Event Viewer — System log, source `LaptopCCTV`.
- Audit trail — authentication, settings, users, deletions, maintenance.

For a bug report, include:

1. App version (`/api/status`), Windows version and Python version.
2. Whether it runs as a service or console.
3. Camera/microphone model and whether the simulator reproduces it.
4. The relevant `app.log` lines with secrets removed.
5. The URL scheme and whether a proxy/VPN is used.
6. `GET /api/status` output (redact IPs/URLs if needed).

Never post your password, setup token, Telegram token, SMTP password, DDNS
credentials or private recordings.

## Known limitations

- Session 0 camera/microphone access is driver-dependent.
- Up to four cameras are supported. Each has its own recorder and motion
  pipeline; live audio and talkback stay with the primary camera. ONVIF
  discovery and stream selection are supported; PTZ is not exposed.
- No automatic Let's Encrypt issuance.
- No built-in 2FA.
- Alert/DDNS secrets are masked but not encrypted at rest.
- The OpenCV fallback does not mux audio and may produce less portable files.
- The app does not redirect HTTP to HTTPS; use a proxy if you need that.
- No pre-event video buffer; use continuous mode if you need footage before
  motion starts.

## Still stuck?

Reproduce with the simulator and a temporary data directory to separate
hardware from application problems:

```powershell
$env:LAPTOP_CCTV_DATA_DIR = "C:\Temp\cctv-test"
$env:LAPTOP_CCTV_PORT = "8099"
.\.venv\Scripts\python.exe backend\manage.py set-json '{"camera":{"source":"simulator"},"recording":{"mode":"off"},"audio":{"enabled":false}}'
.\.venv\Scripts\python.exe backend\run.py --host 127.0.0.1 --port 8099
```

If the simulator works, the issue is camera/audio/driver/network specific. If
it fails, capture the traceback from the console and the log file.

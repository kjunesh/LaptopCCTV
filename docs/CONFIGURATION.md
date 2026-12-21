# Configuration

Lycandrone Server has two configuration layers:

| Layer | Stored in | Changed by | Restart needed |
| --- | --- | --- | --- |
| Startup configuration | `config/config.json` | File editor / installer / environment variables | **Yes** |
| Runtime settings | SQLite `settings` table (JSON, validated) | **Settings** page or `PUT /api/settings` | No |

Runtime settings are validated with Pydantic before they are saved. Invalid
values are rejected with a `400` response and a field-level message; the last
valid configuration stays active.

## Startup configuration

The file is created with defaults on first start. The installer writes
`data_dir` and `port`; everything else can stay at the defaults for a
single-laptop LAN installation.

```json
{
  "host": "0.0.0.0",
  "port": 8080,
  "data_dir": "C:\\ProgramData\\LaptopCCTV",
  "database_url": "",
  "log_level": "INFO",
  "trust_proxy": false,
  "public_url": "",
  "allowed_hosts": ["*"],
  "tls": {
    "enabled": false,
    "certfile": "C:\\ProgramData\\LaptopCCTV\\config\\tls\\server.crt",
    "keyfile": "C:\\ProgramData\\LaptopCCTV\\config\\tls\\server.key"
  }
}
```

| Key | Default | Meaning |
| --- | --- | --- |
| `host` | `0.0.0.0` | Bind address. `0.0.0.0` listens on all IPv4 interfaces; use `127.0.0.1` behind a local reverse proxy. |
| `port` | `8080` | TCP port for HTTP/HTTPS and WebSockets. |
| `data_dir` | `""` | Directory for the database, recordings, snapshots, logs, temp files and the setup token. Empty means the project root, which is convenient for development but not for Program Files. Relative paths are resolved against the project root. `%VAR%` is expanded. |
| `database_url` | `""` | Optional SQLAlchemy URL. Empty uses `sqlite:///<data_dir>/database/laptop_cctv.db`. |
| `log_level` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`. Applies to the application and uvicorn. |
| `trust_proxy` | `false` | Trust `X-Forwarded-For` / `X-Real-IP` and `X-Forwarded-Host`. **Only enable behind a proxy you control.** |
| `public_url` | `""` | Canonical external base URL, e.g. `https://cctv.example.com`. Used in alert links, secure-cookie detection and origin checks. No trailing slash is needed. |
| `allowed_hosts` | `["*"]` | `Host` header allow-list enforced by Starlette. Set explicit hostnames when exposed to the internet. |
| `tls.enabled` | `false` | Serve HTTPS directly from uvicorn. |
| `tls.certfile` | `""` | PEM certificate chain. Relative paths are resolved from the config directory. |
| `tls.keyfile` | `""` | PEM private key. Relative paths are resolved from the config directory. |

The application refuses to start with TLS enabled if either file is missing.
See [REMOTE_ACCESS.md](REMOTE_ACCESS.md) for certificate options.

### Environment overrides

Environment variables override the JSON file at load time. They are useful for
tests, containers and service wrappers.

| Variable | Maps to |
| --- | --- |
| `LAPTOP_CCTV_CONFIG` | Path to the configuration file itself |
| `LAPTOP_CCTV_HOST` | `host` |
| `LAPTOP_CCTV_PORT` | `port` |
| `LAPTOP_CCTV_DATA_DIR` | `data_dir` |
| `LAPTOP_CCTV_DATABASE_URL` | `database_url` |
| `LAPTOP_CCTV_LOG_LEVEL` | `log_level` |
| `LAPTOP_CCTV_PUBLIC_URL` | `public_url` |
| `LAPTOP_CCTV_TRUST_PROXY` | `trust_proxy` (`1`, `true`, `yes`, `on`) |
| `LAPTOP_CCTV_ALLOWED_HOSTS` | Comma-separated `allowed_hosts` |
| `LAPTOP_CCTV_TLS_ENABLED` | `tls.enabled` |
| `LAPTOP_CCTV_TLS_CERT` | `tls.certfile` |
| `LAPTOP_CCTV_TLS_KEY` | `tls.keyfile` |
| `LAPTOP_CCTV_FFMPEG` | Explicit ffmpeg executable path |
| `LAPTOP_CCTV_DOCS` | `1` exposes `/api/docs` and `/api/openapi.json` |
| `LAPTOP_CCTV_BCRYPT_ROUNDS` | bcrypt cost, minimum 4 (tests only) |
| `LAPTOP_CCTV_PYTHON` | Python 3.12 executable used by the installer |
| `LAPTOP_CCTV_SERVICE` | Set to `1` by the service host for status display |

`LAPTOP_CCTV_CONFIG` must be set before the service starts; set it as a system
environment variable or in the service wrapper. The batch files use the
project `config\config.json`.

## Runtime settings reference

All fields are under the JSON root object. Updates are **partial**: send only
the sections or fields you want to change. The server deep-merges the patch
into the current settings and validates the result.

Example:

```json
{
  "camera": { "source": "2", "width": 1920, "height": 1080 },
  "secondary_camera": { "enabled": true, "source": "0", "name": "Laptop Webcam" },
  "recording": { "mode": "continuous", "segment_minutes": 15 },
  "motion": { "sensitivity": 65 }
}
```

### `camera`

| Field | Default | Range / values | Notes |
| --- | --- | --- | --- |
| `name` | `Front Door` | 1-60 chars: letters, digits, space, `. _ - ( )` | Shown in the dashboard, recordings and alerts. |
| `source` | `"0"` | Device index `0`-`32`, `rtsp://`, `rtsps://`, `http://`, `https://`, or `simulator` | `simulator` generates a synthetic test pattern. |
| `backend` | `auto` | `auto`, `dshow`, `msmf`, `any` | Windows capture API. Try `dshow` for older USB cameras and `msmf` for modern built-in cameras. |
| `auto_fallback` | `true` | bool | If the configured source cannot be opened, try another detected camera once. The dashboard shows the active source and offers **Detect cameras** to make the change permanent. |
| `width` / `height` | 1280 / 720 | 320-3840 / 240-2160 (even values) | The driver may choose the nearest supported mode. |
| `fps` | 15 | 1-60 | Capture rate. Motion detection runs at up to 10 checks/s. |
| `fourcc` | `MJPG` | Empty or four characters | `MJPG` often gives higher FPS over USB 2.0; `YUY2` can improve color quality but uses more bandwidth. |
| `stream_fps` | 10 | 1-30, capped at `fps` | JPEG publish rate for the high-profile live stream. |
| `jpeg_quality` | 70 | 40-95 | High-profile JPEG quality. |
| `low_stream_width` | 640 | 320-1280, capped at `width` | Low-profile width; height is scaled. |
| `low_stream_fps` | 5 | 1-15, capped at `stream_fps` | Low-profile rate for slow links and MJPEG. |
| `low_stream_quality` | 55 | 30-90 | Low-profile JPEG quality. |
| `snapshot_quality` | 90 | 50-95 | Motion snapshots and `/api/stream/snapshot.jpg` default. |
| `brightness` | 100 | 50-200 | Software brightness applied to captured frames (100 is unchanged). |

When the camera source or capture fields change, the camera pipeline restarts
automatically. The live WebSocket reconnects on the client side.

### `secondary_camera`

An optional second camera shown beside the primary feed in **Live view**. It
accepts the same capture and JPEG fields as `camera`, plus `enabled`.

| Field | Default | Range / values | Notes |
| --- | --- | --- | --- |
| `enabled` | `false` | bool | Starts a second capture loop for live view and snapshots. |
| `name` | `Laptop Webcam` | 1-60 chars | Shown on the secondary live tile. |
| `source` | `"1"` | Device index, RTSP/HTTP URL, or `simulator` | Must differ from `camera.source` while enabled. |
| `backend` | `auto` | `auto`, `dshow`, `msmf`, `any` | Windows capture API. |
| `auto_fallback` | `true` | bool | Use another detected camera if this source is unavailable. Must still differ from the primary source. |
| `width` / `height` | 1280 / 720 | 320-3840 / 240-2160 | Requested capture size. |
| `fps` | 10 | 1-60 | Capture rate. |
| `fourcc` | `MJPG` | Empty or four characters | `MJPG` is recommended at 720p and above. |
| `stream_fps` | 8 | 1-30, capped at `fps` | JPEG publish rate for the high profile. |
| `jpeg_quality` | 65 | 40-95 | High-profile JPEG quality. |
| `low_stream_width` | 640 | 320-1280, capped at `width` | Low-profile width. |
| `low_stream_fps` | 4 | 1-15, capped at `stream_fps` | Low-profile rate. |
| `low_stream_quality` | 50 | 30-90 | Low-profile JPEG quality. |
| `snapshot_quality` | 90 | 50-95 | `/api/stream/snapshot.jpg?camera=secondary` default. |
| `brightness` | 100 | 50-200 | Software brightness applied to captured frames (100 is unchanged). |

Recording, motion events and alerts are available on every enabled camera;
live audio and talkback stay with the primary camera. The server rejects two
enabled cameras with the same `source`. On a laptop where the USB camera is
source `2` and the integrated webcam is source `0`, configure the integrated
webcam as the secondary camera. Camera 3 and Camera 4 use `cameras.camera3`
and `cameras.camera4` in the same settings map.

### `audio`

| Field | Default | Range | Notes |
| --- | --- | --- | --- |
| `enabled` | `false` | bool | Master switch for microphone capture. |
| `record` | `true` | bool | Include audio in new recordings when `enabled` is true. |
| `live_enabled` | `true` | bool | Offer audio in the live WebSocket when `enabled` is true. |
| `device` | `""` | device name or index as returned by `sounddevice` | Empty uses the Windows default input device. |
| `gain_db` | `0` | -20 to 20 | Software gain applied to PCM samples. |
| `high_pass_hz` | `150` | 0 to 500 | Low-cut filter that removes fan/rumble. `0` disables it. |
| `noise_gate_enabled` | `true` | bool | Downward expander that softens steady hiss between sounds. |
| `noise_gate_threshold_db` | `-40` | -80 to -10 | Blocks below this level are attenuated by 12 dB. |

Audio is captured at the device rate, cleaned up (low-cut, anti-alias,
resample to 16 kHz, noise gate) and emitted as 16 kHz mono PCM16. The recorder
stores a temporary WAV sidecar and the finalizer muxes it into the MP4 as
AAC-LC. If no working input device is available, video recording continues
without audio and the log records the error.

### `recording`

| Field | Default | Range | Notes |
| --- | --- | --- | --- |
| `mode` | `motion` | `off`, `motion`, `continuous` | `off` still records motion events and snapshots; only video files are disabled. |
| `fps` | 12 | 1-30 | Recording frame rate. Keep at or below camera FPS. |
| `segment_minutes` | 10 | 1-120 | Continuous-mode segment length. |
| `retention_days` | 14 | 1-3650 | Delete ready/failed recordings older than this. |
| `event_retention_days` | 90 | 1-3650 | Delete motion-event rows and snapshots older than this. |
| `max_storage_gb` | 50.0 | 0.5-10000 | Total recording quota. Cleanup runs down to 90% of this value. |
| `directory` | `""` | relative path without `..` | Empty uses `<data_dir>/recordings`. Must stay under `data_dir`. |

A recording segment is finalized asynchronously, so the newest file can show a
`recording` or `processing` status for a few seconds after it closes.

### `motion`

| Field | Default | Range | Notes |
| --- | --- | --- | --- |
| `enabled` | `true` | bool | Disable to skip motion detection and event creation. |
| `sensitivity` | `50` | 1-100 | Higher means more sensitive. Converts to a per-pixel threshold of roughly 45 at 50. |
| `min_area_percent` | `0.6` | 0.05-25 | Minimum changed area of the frame, in percent. |
| `cooldown_seconds` | `10` | 1-300 | Minimum gap between distinct motion events. |
| `post_roll_seconds` | `5` | 1-60 | Keep recording after motion stops. Pre-roll is buffered automatically. |
| `consecutive_frames` | `2` | 1-10 | Frames that must exceed the threshold before an event starts. |
| `save_snapshots` | `true` | bool | Save a JPEG snapshot for each event. |

### `security`

| Field | Default | Range | Notes |
| --- | --- | --- | --- |
| `ip_whitelist` | `[]` | up to 100 IP/CIDR entries | Empty allows every IP. Loopback is always allowed for recovery. |
| `login_max_attempts` | `5` | 1-100 | Failed logins per IP inside the window before lockout. |
| `login_window_minutes` | `15` | 1-1440 | Sliding window and lockout duration. |
| `session_hours` | `12` | 1-168 | Sliding session lifetime, capped at 7 absolute days. |

Lockout is per source IP and applies to all usernames. Successful login clears
the failure history for that IP. If `trust_proxy` is false, the TCP peer address
is used.

### `alerts`

| Field | Default | Notes |
| --- | --- | --- |
| `telegram_enabled` | `false` | Requires token and chat ID. |
| `telegram_token` | `""` | BotFather token; masked in API responses. |
| `telegram_chat_id` | `""` | Numeric chat or channel ID. |
| `email_enabled` | `false` | Requires host, sender and recipient. |
| `smtp_host` | `""` | SMTP server hostname. |
| `smtp_port` | `587` | 1-65535. |
| `smtp_user` | `""` | Login username; may be empty for anonymous relays. |
| `smtp_password` | `""` | Masked in API responses. |
| `smtp_from` | `""` | Envelope/header sender; must be a valid address. |
| `smtp_to` | `""` | Comma-separated recipients. |
| `smtp_security` | `starttls` | `starttls`, `ssl` or `none`. |
| `cooldown_seconds` | `300` | 30-86400; global alert cooldown. |
| `attach_snapshot` | `true` | Attach the motion JPEG where possible. |

See [ALERTS.md](ALERTS.md) for provider setup.

### `ddns`

| Field | Default | Notes |
| --- | --- | --- |
| `enabled` | `false` | Start the background updater. |
| `provider` | `duckdns` | `duckdns`, `noip` or `custom`. |
| `domain` | `""` | DuckDNS subdomain (with or without `.duckdns.org`) or No-IP hostname. |
| `token` | `""` | DuckDNS token; masked. |
| `username` / `password` | `""` | No-IP or custom Basic auth; password masked. |
| `custom_url` | `""` | Must start with `http(s)://` and contain `{ip}`. `{domain}` is also replaced. |
| `interval_minutes` | `5` | 5-1440. Failed updates are retried on the next cycle. |

### `system`

| Field | Default | Notes |
| --- | --- | --- |
| `public_ip_enabled` | `true` | Allow public-IP discovery. |
| `public_ip_interval_minutes` | `10` | 5-1440; minimum refresh interval. |
| `update_check_enabled` | `true` | Allow the System page to check internet reachability and the release manifest. |
| `update_manifest_url` | `""` | HTTPS (or HTTP) URL to a JSON release manifest or a GitHub `releases/latest` API response. Empty disables release checks. |

## Secrets

`telegram_token`, `smtp_password`, `ddns.token` and `ddns.password` are never
returned by `GET /api/settings`. They are replaced with `********` and their
presence is reported in `secret_status`.

- Sending `********` back leaves the stored secret unchanged.
- To clear a secret, add its dotted path to `clear_secrets`:

```json
{
  "alerts": { "telegram_enabled": false },
  "clear_secrets": ["alerts.telegram_token"]
}
```

`clear_secrets` accepts only those four paths. Unknown paths are rejected.

## What applies immediately

| Change | Effect |
| --- | --- |
| Camera fields | Camera thread reopens the device with the new settings. |
| Motion fields | Detector is reconfigured; the next frame uses the new thresholds. |
| Recording mode | Current session is closed; the recorder restarts in the new mode. |
| Recording retention / quota | Next retention pass (at most 30 minutes) uses the new limits. |
| Audio fields | Audio manager restarts capture when needed. |
| Security fields | Whitelist and login limits apply to the next request/login. Session hours apply to new sessions and sliding refresh. |
| Alerts fields | Next motion event uses the new configuration. |
| DDNS fields | Background loop wakes and applies the new provider. |
| Startup fields | Require a service restart. |

## Backup and reset

Back up the entire `data_dir` while the service is stopped, or at minimum:

```text
database/laptop_cctv.db
database/laptop_cctv.db-wal
database/laptop_cctv.db-shm
recordings/
snapshots/
config/setup_token.txt   (only before setup)
```

To reset **runtime settings** to defaults, stop the service and delete the
`runtime` row from the `settings` table, then start it again:

```powershell
sqlite3 C:\ProgramData\LaptopCCTV\database\laptop_cctv.db "DELETE FROM settings WHERE key='runtime';"
```

A full factory reset means removing the database and media directories. This is
destructive and logs out all users. See [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

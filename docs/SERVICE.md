# Windows service

`service\laptopcctv_service.py` hosts the FastAPI/uvicorn application inside the
Windows Service Control Manager (SCM). It starts automatically at boot, before
any user signs in, and runs without a console window.

## Requirements

- Windows 10/11, 64-bit.
- Python 3.12 with `pywin32` installed in the project virtual environment.
- Administrator rights to register, start, stop and remove the service.
- The application files and virtual environment in a stable location. The
  installer uses `C:\Program Files\LaptopCCTV`.

## Install and control

The batch files in `service\` must be run from an **elevated** command prompt.
They use `.venv\Scripts\python.exe` relative to the project root.

| File | Action |
| --- | --- |
| `install_service.bat` | Register with automatic startup, configure restart-on-failure, start it |
| `remove_service.bat` | Stop and unregister the service (keeps data) |
| `start_service.bat` | Start the service and show its status |
| `stop_service.bat` | Graceful stop |
| `restart_service.bat` | Stop, wait, start |
| `service_status.bat` | Query state and configuration |

Equivalent direct commands:

```bat
.venv\Scripts\python.exe service\laptopcctv_service.py --startup auto install
.venv\Scripts\python.exe service\laptopcctv_service.py --wait 30 start
.venv\Scripts\python.exe service\laptopcctv_service.py --wait 30 stop
.venv\Scripts\python.exe service\laptopcctv_service.py remove
```

The service name is `LaptopCCTV`; the display name is `Laptop CCTV Server`.
`sc.exe query LaptopCCTV` shows the current state. The installer also sets
recovery actions: restart after 5 s, then 15 s, then 60 s, resetting the failure
counter after one day.

`debug` runs the same host in the current console and is useful for diagnosing
startup failures:

```bat
.venv\Scripts\python.exe service\laptopcctv_service.py debug
```

## Service Python environment

`pythonservice.exe` embeds Python but does not process the virtual
environment's `.pth` files. Without extra configuration it cannot import
`servicemanager`, and the SCM reports **error 7000/7009** while the Application
log shows:

```text
ModuleNotFoundError: No module named 'servicemanager'
```

Every `install` and `update` command therefore writes a per-service
`Environment` value under
`HKLM\SYSTEM\CurrentControlSet\Services\LaptopCCTV`:

- `PYTHONPATH` — the venv `site-packages`, `win32`, `win32\lib` and
  `pythonwin` folders;
- `PATH` — the venv `pywin32_system32` folder, the base Python installation
  (for `python312.dll`) and the machine `PATH`.

The installer and `install_service.bat` both call this automatically; no manual
step is required. Re-run `install` or `update` after moving the installation,
replacing Python or rebuilding `.venv`.

To verify the value from an elevated prompt:

```bat
reg query "HKLM\SYSTEM\CurrentControlSet\Services\LaptopCCTV" /v Environment
```

## Configuration

The service reads `config\config.json` from the installation root. Set the
`LAPTOP_CCTV_CONFIG` environment variable before starting the service to use a
different file. The variable must be visible to the service account; a system
environment variable is the simplest option.

Data paths come from `data_dir` in that file. The installer writes
`C:\ProgramData\LaptopCCTV`, so recordings, the database, logs and the setup
token live outside Program Files and survive upgrades.

If you change `host`, `port`, `data_dir`, `database_url`, TLS files,
`trust_proxy`, `public_url` or `allowed_hosts`, restart the service. Runtime
settings such as camera resolution, motion sensitivity, recording mode, alerts
and DDNS do **not** need a restart.

## Service account and Session 0

The installer registers the service as **LocalSystem** (`LocalSystem` is the
pywin32 default when no username is supplied). LocalSystem can start before
login and access `ProgramData`.

The important limitation is **Session 0 isolation**. Services run in Session 0,
which has no interactive desktop. Some webcam and microphone drivers only
expose devices to an interactive user session. Depending on your hardware you
may see:

- camera opens but returns no frames;
- `DirectShow`/`MSMF` errors in `logs\service.log` or `app.log`;
- microphone device not found;
- camera works in the console version but not as a service.

This is a Windows/driver limitation, not an application bug. Options:

1. **Run the console version while signed in** and use Task Scheduler
   ("At log on") if you do not need pre-login operation.
2. **Use a dedicated service account** that has device access and "Log on as a
   service" rights:

   ```bat
   .venv\Scripts\python.exe service\laptopcctv_service.py ^
     --username .\CCTVService --password "***" update
   ```

   Create the account, sign in once to initialize its profile and test the
   camera in the Windows Camera app. Grant it read/write access to the
   installation directory and `C:\ProgramData\LaptopCCTV`.
3. **Use a network camera (RTSP)** so capture does not depend on a local USB
   device or user session.
4. **Run the service interactively** (`--interactive`) only as a diagnostic.
   It displays a desktop interaction warning and is not a secure production
   configuration.

Always test camera and microphone access after changing the account.

## Logs

| Log | Location |
| --- | --- |
| Application | `%ProgramData%\LaptopCCTV\logs\app.log` (rotating, 10 MB × 5) |
| Service host | `<install>\logs\service.log` (rotating, 5 MB × 3) |
| Windows Event Log | **Windows Logs → System**, source `LaptopCCTV` |

The service writes start/stop and fatal errors to the Event Log through
`servicemanager`. If the install directory is read-only, the file log is
skipped and only the Event Log receives service-host messages.

Common entries:

```text
Laptop CCTV Server starting
Starting Laptop CCTV Server 1.1.0 from C:\Program Files\LaptopCCTV\config\config.json
Listening on http://0.0.0.0:8080 (TLS off)
Stop requested; shutting down the CCTV server
```

## Startup sequence

1. SCM starts the service.
2. The host reports `SERVICE_RUNNING`.
3. `load_startup_config` reads and validates the config and creates data
   directories.
4. `create_app` builds the FastAPI app; uvicorn starts the lifespan.
5. The lifespan opens SQLite, creates missing tables, loads settings, creates
   the first-run setup token if no users exist, and starts the recorder,
   retention, audio, camera and DDNS workers.
6. `/healthz` returns `200` once the HTTP server is listening. The camera may
   still be connecting; check `/api/status` or the dashboard.

The installer waits up to 45 seconds for `/healthz` and logs the tail of
`app.log` if it fails.

## Stop and restart behavior

- `SvcStop` sets `uvicorn.Server.should_exit` and signals the stop event.
- Uvicorn stops accepting connections, then the lifespan shuts down DDNS,
  camera, retention, recorder and audio, waits briefly for alert deliveries and
  closes the database.
- Active recordings are finalized before the writer exits. A hard kill or power
  loss can leave `recording`/`processing` rows; retention marks records older
  than six hours as failed on the next pass.
- Graceful shutdown has a 15-second uvicorn timeout. The recorder finalizer may
  need a few seconds per pending file; the SCM stop timeout should be generous.

If stops hang, check whether ffmpeg is finalizing a large file. Do not kill the
process repeatedly; wait for the finalizer, then inspect `app.log`.

## Health checks

```powershell
Invoke-WebRequest http://127.0.0.1:8080/healthz -UseBasicParsing
sc.exe query LaptopCCTV
Get-Content C:\ProgramData\LaptopCCTV\logs\app.log -Tail 40
```

`/healthz` is intentionally unauthenticated and contains only status,
version, uptime and a camera-online boolean. It does not expose camera images.

## Upgrade

1. Back up `C:\ProgramData\LaptopCCTV`.
2. Stop the service: `.\service\stop_service.bat`.
3. Run the new installer; it stops/removes the old registration, replaces
   application files, reinstalls dependencies and starts the service.
4. Verify the dashboard, camera, recording and settings.

The installer preserves the existing `config\config.json` and the data
directory. Missing database tables are created at startup; this release does
not perform destructive schema migrations.

## Uninstall

Use **Settings → Apps → Laptop CCTV Server → Uninstall**, or run
`C:\Program Files\LaptopCCTV\unins000.exe`.

The uninstaller:

1. Stops the service.
2. Deletes the `LaptopCCTV` service registration.
3. Removes the Windows Firewall rule.
4. Deletes application files, `.venv` and local app config.
5. **Keeps** `C:\ProgramData\LaptopCCTV` (database, recordings, snapshots,
   logs).

To remove data too, use the helper as an administrator:

```powershell
.\installer\scripts\uninstall.ps1 `
  -InstallDir "C:\Program Files\LaptopCCTV" `
  -DataDir "C:\ProgramData\LaptopCCTV" `
  -RemoveData
```

The helper refuses obviously unsafe paths (drive roots, Program Files,
ProgramData and SystemRoot).

## Troubleshooting service start

| Symptom | Check |
| --- | --- |
| `Access is denied` when installing | Run the prompt as Administrator. |
| Service starts then stops immediately | `logs\service.log`, `app.log`, Event Viewer. Usually a config or port error. |
| `Python was not found` | `.venv` is missing; run the installer or create it. |
| `ModuleNotFoundError: No module named 'servicemanager'` (Application log) | The service `Environment` is missing. Re-run `--startup auto update` as Administrator; see [Service Python environment](#service-python-environment). |
| `pywin32` import error | `.\venv\Scripts\pip install pywin32`; run `python -m pywin32_postinstall -install` if needed. |
| Port already in use | `netstat -ano | findstr :8080`; change `port` or stop the conflicting process. |
| Service not visible in `services.msc` | Registration failed; re-run install as Administrator. |
| Camera works in console, not service | Session 0/driver limitation; see the section above. |
| Service stuck in `STOP_PENDING` | A finalizer or camera thread is blocked. Check logs; reboot if it does not clear. |

For deeper diagnostics see [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

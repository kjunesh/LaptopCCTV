# Windows service

`laptopcctv_service.py` hosts the FastAPI/uvicorn application inside the
Windows Service Control Manager. It starts at boot before any user signs in and
does not require a desktop session.

## Commands

Run these from an **Administrator** command prompt. The batch files assume the
project virtual environment is at `.venv\Scripts\python.exe`.

| File | Action |
| --- | --- |
| `install_service.bat` | Register the service (automatic startup) and start it |
| `remove_service.bat` | Stop and unregister the service (keeps data) |
| `start_service.bat` | Start the service and show its status |
| `stop_service.bat` | Stop the service gracefully |
| `restart_service.bat` | Stop, wait, then start |
| `service_status.bat` | Query the service state and configuration |

Equivalent direct commands:

```bat
.venv\Scripts\python.exe service\laptopcctv_service.py --startup auto install
.venv\Scripts\python.exe service\laptopcctv_service.py --wait 30 start
.venv\Scripts\python.exe service\laptopcctv_service.py --wait 30 stop
.venv\Scripts\python.exe service\laptopcctv_service.py remove
```

`debug` runs the service host in the current console and is useful for
diagnostics:

```bat
.venv\Scripts\python.exe service\laptopcctv_service.py debug
```

## Service Python environment

`pythonservice.exe` does not load the virtual environment's `.pth` files, so it
cannot import `servicemanager` on its own. `install` and `update` write a
per-service `Environment` value containing `PYTHONPATH` (the venv
`site-packages`, `win32`, `win32\lib` and `pythonwin` folders) and a `PATH`
that includes `pywin32_system32` and the base Python installation. This is
automatic; re-run `install` or `update` after moving the project or rebuilding
`.venv`. See `docs/SERVICE.md` for details.

## Configuration

The service reads `config\config.json` from the installation directory. Set
`LAPTOP_CCTV_CONFIG` before starting the service if the configuration lives
elsewhere. Data paths (`data_dir`) can point at `C:\ProgramData\LaptopCCTV` so
recordings and the database are outside `Program Files`.

## Logs

* Application log: `%ProgramData%\LaptopCCTV\logs\app.log`
* Service-host log: `<install>\logs\service.log`
* Windows Event Viewer: **Windows Logs > System**, source `LaptopCCTV`

## Service account

The installer registers the service as **LocalSystem**, which is required to
start before login. If your webcam or microphone driver is tied to a user
session, Windows may not expose it to Session 0. In that case, either run the
console version while a user is signed in, or install the service with a
dedicated account that has device access:

```bat
.venv\Scripts\python.exe service\laptopcctv_service.py --username .\CCTVService --password "***" update
```

Test camera access after changing the account. See `docs/SERVICE.md`.

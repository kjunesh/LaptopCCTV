# Installation

Lycandrone Server runs on Windows 10/11 (64-bit) with Python 3.12. There are
two supported installation paths:

1. **Installer (recommended for production):** `Lycandrone-Server-Setup-3.0.0.exe`
   installs the app, creates a virtual environment, registers the Windows
   service, opens the firewall and starts the setup wizard.
2. **Manual / development:** clone or copy the project, create `.venv`, install
   `backend\requirements.txt`, and run `backend\run.py`.

## Prerequisites

- Windows 10 or Windows 11, 64-bit.
- Administrator rights for the service, firewall, and files under
  `C:\Program Files`.
- Python 3.12.x, 64-bit. The bundled installer can provide it, or install it
  from <https://www.python.org/downloads/windows/> and enable **Add Python to
  PATH**.
- A webcam and optional microphone. Test them in the Windows Camera app before
  installing. A second camera can be enabled later for a simultaneous live
  view; recording still uses the primary camera.
- Enough free disk space for recordings. The default policy keeps 14 days and
  caps storage at 50 GB, but both are configurable.
- A static LAN address or DHCP reservation for the laptop is recommended so the
  dashboard URL does not change.

## Installer build (developer machine)

Install [Inno Setup 6.3+](https://jrsoftware.org/isdl.php), then:

```powershell
cd LaptopCCTV
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\installer\build_installer.ps1 -Bundle
```

`-Bundle` downloads Python 3.12 and Windows wheels into `installer\build` and
produces an installer that can install without internet access. The output is
`dist\Lycandrone-Server-Setup-3.0.0.exe`.

Without `-Bundle`, the installer expects Python 3.12 and internet access on the
target machine. See [installer/README.md](../installer/README.md).

If PowerShell blocks local scripts, use `installer\build_installer.cmd -Bundle`
or run:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\installer\build_installer.ps1 -Bundle
```

## Interactive install

1. Run `Lycandrone-Server-Setup-3.0.0.exe` as Administrator.
2. Choose the install directory (default `C:\Program Files\Lycandrone`).
3. Keep the **desktop shortcut** and **Windows Firewall** tasks selected.
4. Wait for **Configuring Lycandrone Server**. The installer:
   - creates `.venv` and installs dependencies;
   - writes `config\config.json` with
     `data_dir=C:\ProgramData\LaptopCCTV`;
   - registers the `LaptopCCTV` service for automatic startup;
   - starts the service and waits for `/healthz`;
   - writes `LaptopCCTV.url` and creates shortcuts;
   - displays the first-run setup token and opens the setup wizard.
5. Copy the setup token if the browser does not open automatically. It is also
   stored in `C:\ProgramData\LaptopCCTV\config\setup_token.txt`.
6. Create the administrator account, then sign in.

The setup wizard is only available while no users exist. The token file is
deleted after setup completes.

## Silent install

```bat
Lycandrone-Server-Setup-3.0.0.exe /SILENT /SUPPRESSMSGBOXES /NORESTART /TASKS="desktopicon,firewall"
```

The service is still installed and started. No browser or token dialog opens.
Read the token from `C:\ProgramData\LaptopCCTV\config\setup_token.txt`, then
open `http://127.0.0.1:8080/setup`.

Useful silent switches:

| Switch | Purpose |
| --- | --- |
| `/DIR="D:\Apps\Lycandrone"` | Custom install directory |
| `/TASKS="firewall"` | Open the firewall, no desktop icon |
| `/TASKS=""` | No optional tasks |
| `/LOG="C:\Temp\cctv-install.log"` | Inno Setup log |
| `/VERYSILENT` | No wizard at all |

## Manual install

```powershell
cd C:\path\to\LaptopCCTV
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend\requirements.txt

# Configure data outside the source tree (optional but recommended):
Copy-Item config\config.json.example config\config.json
notepad config\config.json   # set data_dir to C:\ProgramData\LaptopCCTV
```

Start in the console first to validate the camera and microphone:

```powershell
python backend\run.py
```

Open <http://127.0.0.1:8080/> and complete setup. Then install the service:

```powershell
# Elevated PowerShell
.\service\install_service.bat
```

Or register it directly:

```powershell
.\.venv\Scripts\python.exe service\laptopcctv_service.py --startup auto install
.\.venv\Scripts\python.exe service\laptopcctv_service.py --wait 30 start
```

Registration also writes the service's `PYTHONPATH` and `PATH` (the pywin32
host does not load the venv `.pth` files). If the Application event log shows
`ModuleNotFoundError: No module named 'servicemanager'`, apply the value again
from an elevated prompt and restart:

```powershell
.\.venv\Scripts\python.exe service\laptopcctv_service.py --startup auto update
.\.venv\Scripts\python.exe service\laptopcctv_service.py --wait 30 start
```

## Ports and firewall

The dashboard listens on `0.0.0.0:8080` by default. To change it:

1. Edit `config\config.json` (`host`, `port`).
2. Restart the service:
   `.\service\restart_service.bat`.
3. Add a firewall rule for the new port, or re-run the installer.

The installer creates an inbound TCP rule for the configured port on the
**Domain** and **Private** profiles. Public-profile access is intentionally not
opened by default. If you use port forwarding, create a separate rule for the
Public profile and restrict it to the expected source addresses.

Check the rule:

```powershell
Get-NetFirewallRule -DisplayName "Lycandrone Server*" | Format-List
```

## First-run setup

The setup token is generated on first start and stored at:

```text
<data_dir>\config\setup_token.txt
```

For the installer this is
`C:\ProgramData\LaptopCCTV\config\setup_token.txt`.

You can also retrieve it from an elevated prompt:

```powershell
.\.venv\Scripts\python.exe backend\manage.py setup-token
```

If the token is lost before setup completes, run the command above (or delete
the token file and restart the service) to generate a new one. After a user
exists, the token is invalid and the setup API returns `409`.

## Upgrades and clean reinstalls

The installer upgrades in place by default:

1. Back up `C:\ProgramData\LaptopCCTV` (database, recordings, snapshots,
   config).
2. Stop the service (`.\service\stop_service.bat`).
3. Run the new installer. It stops/removes the old service registration,
   replaces application files, reinstalls dependencies, and starts the service
   again.
4. Verify the dashboard and settings after the upgrade.

Existing `config\config.json` and the data directory are preserved. Database
schema changes are applied automatically at startup; this release creates any
missing tables but does not perform destructive migrations.

If a previous installation is detected, the interactive installer asks whether
to **remove the old program files and virtual environment for a clean
reinstall**. Choosing **Yes** deletes `{app}\.venv`, `backend`, `frontend`,
`service`, `docs`, `installer`, `logs` and `temp` before copying the new files.
`config\config.json` and `C:\ProgramData\LaptopCCTV` are always kept, so the
database, recordings and settings survive. Silent installs keep the existing
files unless you pass `/CLEAN`:

```powershell
Lycandrone-Server-Setup-3.0.0.exe /VERYSILENT /CLEAN
```

The setup token is only valid until the first administrator exists. On startup
a leftover token from an interrupted setup is deleted once a user exists, and
the setup page validates any token cached by the browser before reusing it.
That means a reinstall never submits an old token and reports *invalid setup
token*; the installer opens `/login` when an account already exists and
`/setup` (with the current token) only when first-run setup is still needed.

## Uninstall

Use **Settings → Apps → Lycandrone Server → Uninstall**, or run the uninstaller
from `C:\Program Files\Lycandrone\unins000.exe`.

The uninstaller stops and removes the service and firewall rule, then deletes
the application files, `.venv` and local app config. It keeps
`C:\ProgramData\LaptopCCTV` so recordings and the database survive an
uninstall/reinstall. Delete that directory manually to remove all user data.

To remove data as part of a scripted uninstall:

```powershell
.\installer\scripts\uninstall.ps1 `
  -InstallDir "C:\Program Files\Lycandrone" `
  -DataDir "C:\ProgramData\LaptopCCTV" `
  -RemoveData
```

## Verification

After install:

```powershell
Invoke-WebRequest http://127.0.0.1:8080/healthz -UseBasicParsing
sc.exe query LaptopCCTV
Get-Content C:\ProgramData\LaptopCCTV\logs\app.log -Tail 40
```

Expected: HTTP 200 with `{"status":"ok",...}`, service `RUNNING`, and camera
initialization messages in the log.

## Troubleshooting install issues

| Symptom | Fix |
| --- | --- |
| `Python 3.12 was not found` | Install Python 3.12 64-bit, or build the installer with `-Bundle` |
| `pip` fails / no internet | Use `-Bundle`, check proxy settings, or install from a wheelhouse |
| Service starts then stops | Check `logs\service.log`, `C:\ProgramData\LaptopCCTV\logs\app.log`, Event Viewer |
| Port already in use | Change `port` in `config\config.json`, restart, add firewall rule |
| Setup page says setup is complete | Sign in at `/login`; users already exist |
| Camera offline | Check Windows Camera app, `camera.source`, driver, and Session 0 notes |
| Browser cannot connect from LAN | Check firewall, host `0.0.0.0`, IP address, and network profile |

See [TROUBLESHOOTING.md](TROUBLESHOOTING.md) for more.

# Windows installer

The installer is built with **Inno Setup 6.3 or newer**. It installs a new copy
of the app into `C:\Program Files\Lycandrone`, stores runtime data in
`C:\ProgramData\LaptopCCTV`, creates a Python virtual environment, registers
the `LaptopCCTV` service for automatic startup, opens the firewall, creates
shortcuts and launches the setup wizard. The service and data identifiers are
kept for seamless upgrades from earlier Lycandrone builds.

## Build

```powershell
# One-time: install Inno Setup 6.3+ from https://jrsoftware.org/isdl.php
# and create the project virtual environment:
python -m venv .venv
.\.venv\Scripts\pip install -r backend\requirements.txt

# Small online installer:
.\installer\build_installer.ps1

# Recommended offline installer: includes Python 3.12 and all wheels.
.\installer\build_installer.ps1 -Bundle

# Offline installer with Visual C++ Redistributable (for camera/audio on clean machines):
.\installer\build_installer.ps1 -Bundle -IncludeVCpp

# Rebuild a clean bundle after dependency changes:
.\installer\build_installer.ps1 -Bundle -Clean

# Skip pytest, or use a custom Inno Setup path:
.\installer\build_installer.ps1 -SkipTests -InnoCompiler "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
```

If PowerShell reports *"running scripts is disabled on this system"*, either
run the CMD wrapper (it bypasses the policy only for this build):

```bat
installer\build_installer.cmd -Bundle
```

or bypass the policy for the current PowerShell process:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\installer\build_installer.ps1 -Bundle
```

To allow signed local scripts permanently without administrator rights:

```powershell
Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
```

The output is `dist\Lycandrone-Server-Setup-3.0.0.exe`.

`-Bundle` downloads the official Python 3.12 installer and Windows wheels into
`installer\build`. Those files are **not** committed to source control and can
be reused for later builds. The installer passes them to the post-install
script, which installs dependencies without PyPI when the wheel bundle is
present (`-Offline` can be added for strict offline deployments).

`-IncludeVCpp` downloads the Visual C++ Redistributable 2015-2022 (x64) which
is required for camera and audio support on clean Windows installations.

Without `-Bundle`, the target PC needs Python 3.12 (64-bit) installed and
internet access for `pip install`.

## Silent install

```bat
Lycandrone-Server-Setup-3.0.0.exe /SILENT /SUPPRESSMSGBOXES /NORESTART /TASKS="desktopicon,firewall,installvcredist"
```

The post-install step still registers and starts the service. It does not open
a browser or show the setup-token dialog. Read the first-run token from:

```text
C:\ProgramData\LaptopCCTV\config\setup_token.txt
```

For a fully offline silent install, build with `-Bundle` and run the resulting
installer with the same silent switches.

## Installer actions

1. Stops and removes a previous `LaptopCCTV` service registration.
2. Copies application files, logo assets, docs, service scripts and the Inno helper scripts.
3. Installs Python 3.12 if missing and a bundled Python installer is present.
4. Creates `.venv` and installs `backend\requirements-runtime.txt`.
5. Writes `config\config.json` with `data_dir=C:\ProgramData\LaptopCCTV` and
   port `8080` if a config does not already exist.
6. Creates a Domain/Private Windows Firewall rule for the dashboard port.
7. Optionally installs Visual C++ Redistributable (if `/TASKS=installvcredist` or bundled).
8. Registers and starts the `LaptopCCTV` Windows service, with restart-on-
   failure recovery.
9. Waits for `/healthz`, writes `LaptopCCTV.url`, then opens `/setup` (or
   `/login` if an administrator already exists).
10. Shows the one-time setup token in an interactive install.

## Uninstall

The uninstaller stops and removes the service and firewall rule, then deletes
the application files, virtual environment and local app config. **User data
under `C:\ProgramData\LaptopCCTV` is kept** so recordings, events, the database
and logs survive an uninstall/reinstall. Delete that folder manually if you
want to remove all data.

To remove it from an elevated PowerShell:

```powershell
.\installer\scripts\uninstall.ps1 -InstallDir "C:\Program Files\Lycandrone" -DataDir "C:\ProgramData\LaptopCCTV" -RemoveData
```

## Manual post-install

If Inno Setup cannot run the helper, run it manually as Administrator:

```powershell
.\installer\scripts\postinstall.ps1 `
  -InstallDir "C:\Program Files\Lycandrone" `
  -DataDir "C:\ProgramData\LaptopCCTV" `
  -Interactive
```

For offline installation with bundled dependencies:

```powershell
.\installer\scripts\postinstall.ps1 `
  -InstallDir "C:\Program Files\Lycandrone" `
  -DataDir "C:\ProgramData\LaptopCCTV" `
  -BundleDir "C:\path\to\bundle" `
  -Offline
```

## Remote installation

Use `install_remote.ps1` to deploy to other machines:

```powershell
# Local silent install with all tasks
.\install_remote.ps1

# Install on remote machine via WinRM
.\install_remote.ps1 -TargetMachine "DESKTOP-ABC123" -Credential (Get-Credential)

# Specify custom installer path
.\install_remote.ps1 -InstallerPath ".\dist\Lycandrone-Server-Setup-3.0.0.exe"
```

## Verification

Use `install_and_check.ps1` to install and verify the deployment:

```powershell
# Install and verify
.\install_and_check.ps1

# Only verify existing installation (skip install)
.\install_and_check.ps1 -SkipInstall
```

## Cross-machine deployment checklist

For the installer to work on a clean target machine:

1. **Build with `-Bundle -IncludeVCpp`** - includes Python, all wheels, and VC++ redist
2. **Run installer with `/TASKS=firewall,installvcredist`** - opens firewall and installs VC++ redist
3. **Ensure WinRM is configured** for remote installs: `Enable-PSRemoting -Force`
4. **Target must be Windows 10/11 x64** (MinVersion=10.0 enforced)
5. **Admin rights required** on target machine

See `docs/INSTALL.md` for prerequisites, upgrade notes and troubleshooting.

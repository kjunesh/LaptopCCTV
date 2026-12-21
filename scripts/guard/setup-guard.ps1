# Lycan Guard setup for a new Windows host.
# Run from an elevated PowerShell after unpacking the guard bundle to C:\LycanGuard.
#
#   .\setup-guard.ps1                 # full setup
#   .\setup-guard.ps1 -DryRun         # show what would happen
#   .\setup-guard.ps1 -SkipBridge     # no WhatsApp bridge
#
# Secrets and WhatsApp pairing are never automated: the script prints the
# manual steps at the end.

[CmdletBinding()]
param(
    [string]$InstallDir = 'C:\LycanGuard',
    [string]$PythonExe = '',
    [switch]$SkipVenv,
    [switch]$SkipBridge,
    [switch]$SkipTasks,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$Bundle = $PSScriptRoot
$Failures = 0

function Write-Head([string]$Message) { Write-Host "`n== $Message ==" -ForegroundColor Cyan }
function Write-Ok([string]$Message) { Write-Host "  ok   $Message" -ForegroundColor Green }
function Write-Warn2([string]$Message) { Write-Host "  warn $Message" -ForegroundColor Yellow }
function Write-Bad([string]$Message) { Write-Host "  FAIL $Message" -ForegroundColor Red; $script:Failures++ }

function Invoke-Step([string]$Name, [scriptblock]$Body) {
    Write-Head $Name
    if ($DryRun) { Write-Ok 'dry run - skipped'; return }
    try { & $Body } catch { Write-Bad "$Name - $($_.Exception.Message)" }
}

function Resolve-BasePython {
    if ($PythonExe) { return $PythonExe }
    $candidates = @()
    if (Get-Command py -ErrorAction SilentlyContinue) { $candidates += @(@('py', '-3.12'), @('py', '-3.11')) }
    if (Get-Command python -ErrorAction SilentlyContinue) { $candidates += @(@('python')) }
    foreach ($candidate in $candidates) {
        try {
            $output = & $candidate[0] $candidate[1..($candidate.Length - 1)] -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $output) { return ($output | Select-Object -Last 1) }
        } catch { }
    }
    throw 'No Python 3.11/3.12 found. Install Python 3.12 or pass -PythonExe <path>.'
}

function Register-GuardTask {
    $venvPythonw = Join-Path $InstallDir '.venv\Scripts\pythonw.exe'
    if (-not (Test-Path -LiteralPath $venvPythonw)) { throw "missing $venvPythonw" }
    $user = "$env:USERDOMAIN\$env:USERNAME"
    $action = New-ScheduledTaskAction -Execute $venvPythonw -Argument '-m lycan guard' -WorkingDirectory $InstallDir
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
        -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName 'Lycan Guard' -Action $action -Trigger $trigger `
        -Principal $principal -Settings $settings -Force | Out-Null
    Start-ScheduledTask -TaskName 'Lycan Guard'
    Write-Ok "task 'Lycan Guard' registered"
}

Write-Host "Lycan Guard setup  ($InstallDir)" -ForegroundColor Cyan
if ($DryRun) { Write-Host 'DRY RUN - no changes will be made' -ForegroundColor Yellow }

if (-not (Test-Path -LiteralPath (Join-Path $InstallDir 'lycan\guard.py'))) {
    Write-Bad "guard code not found under $InstallDir. Unpack the bundle first."
}

if ($Failures -eq 0) {
    Invoke-Step 'Python environment' {
        $venv = Join-Path $InstallDir '.venv'
        $venvPython = Join-Path $venv 'Scripts\python.exe'
        if (-not $SkipVenv) {
            if (-not (Test-Path -LiteralPath $venvPython)) {
                $base = Resolve-BasePython
                Write-Ok "base python: $base"
                & $base -m venv $venv
                if ($LASTEXITCODE -ne 0) { throw 'venv creation failed' }
            }
            & $venvPython -m pip install --upgrade pip --quiet
            & $venvPython -m pip install -r (Join-Path $InstallDir 'requirements-guard.txt')
            if ($LASTEXITCODE -ne 0) { throw 'pip install failed' }
        }
        if (-not (Test-Path -LiteralPath $venvPython)) { throw 'guard venv missing' }
        Write-Ok "guard python: $venvPython"
    }

    Invoke-Step 'Environment file' {
        $envPath = Join-Path $InstallDir '.env'
        if (Test-Path -LiteralPath $envPath) {
            Write-Ok '.env already exists (kept)'
        } else {
            Copy-Item -LiteralPath (Join-Path $Bundle 'env.guard.example') -Destination $envPath
            Write-Warn2 "created $envPath - fill in LYCAN_CCTV_PASSWORD and check the paths"
        }
    }

    Invoke-Step 'Guard data files' {
        $dataDir = Join-Path $InstallDir '.lycan'
        New-Item -ItemType Directory -Path $dataDir -Force | Out-Null
        $triggers = Join-Path $dataDir 'guard-triggers.json'
        if (-not (Test-Path -LiteralPath $triggers)) {
            Copy-Item -LiteralPath (Join-Path $InstallDir 'packaging\guard-triggers.example.json') -Destination $triggers
            Write-Ok 'created .lycan\guard-triggers.json from the example'
        } else {
            Write-Ok 'guard-triggers.json already exists (kept)'
        }
    }

    if (-not $SkipTasks) {
        Invoke-Step 'Scheduled tasks' {
            Register-GuardTask
            $watchdog = Join-Path $InstallDir 'packaging\guard-watchdog.ps1'
            if (Test-Path -LiteralPath $watchdog) {
                powershell -NoProfile -ExecutionPolicy Bypass -File $watchdog -Install
                if ($LASTEXITCODE -ne 0) { throw 'watchdog registration failed' }
                Write-Ok "task 'Lycan Guard Watchdog' registered"
            } else {
                Write-Warn2 'guard-watchdog.ps1 not found; watchdog skipped'
            }
        }
    }

    if (-not $SkipBridge) {
        Invoke-Step 'WhatsApp bridge' {
            $bridgeInstaller = Join-Path $InstallDir 'packaging\whatsapp-bridge\install.ps1'
            if (-not (Test-Path -LiteralPath $bridgeInstaller)) { throw 'whatsapp bridge installer not found' }
            if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
                throw 'Node.js 20+ is required for the WhatsApp bridge (https://nodejs.org)'
            }
            powershell -NoProfile -ExecutionPolicy Bypass -File $bridgeInstaller
            if ($LASTEXITCODE -ne 0) { throw 'whatsapp bridge install failed' }
            Write-Ok 'bridge installed and started'
        }
    }
}

Write-Head 'Next steps'
Write-Host @"
  1. Edit $InstallDir\.env:
       - LYCAN_CCTV_PASSWORD = your dashboard password
       - check model and CCTV paths
  2. Start the guard and check the log:
       $InstallDir\.venv\Scripts\python.exe -m lycan guard --once
  3. Pair WhatsApp (if the bridge was installed):
       open http://127.0.0.1:5678/ and scan the QR
       set "targetPhone" in $InstallDir\whatsapp-bridge\config.json
       set a "webhookSecret" and the same secret in Lycandrone Settings -> Alerts
  4. Enable WhatsApp alerts in Lycandrone and press "Send test WhatsApp webhook".
  5. Enroll your dogs and people from the Lycan Guard tab.
  Full guide: $InstallDir\INSTALL-GUARD.md
"@ -ForegroundColor Gray

if ($Failures -gt 0) { exit 1 } else { exit 0 }

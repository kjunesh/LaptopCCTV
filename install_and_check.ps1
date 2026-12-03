# Script to install Lycandrone Server and verify features
# Usage: .\install_and_check.ps1 [-InstallerPath <path>] [-SkipInstall]

[CmdletBinding()]
param(
    [string]$InstallerPath = "",
    [switch]$SkipInstall
)

$ErrorActionPreference = 'Continue'

Write-Host "=== Lycandrone Server Installation and Verification ==="

# Determine the installer path
if (-not $InstallerPath) {
    $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
    $InstallerPath = Join-Path $scriptDir "dist\Lycandrone-Server-Setup-3.0.0.exe"
}

$InstallerPath = (Resolve-Path -LiteralPath $InstallerPath -ErrorAction SilentlyContinue).Path
if (-not $InstallerPath -or -not (Test-Path -LiteralPath $InstallerPath)) {
    Write-Host "ERROR: Local installer not found at $InstallerPath"
    Write-Host "Build the installer first with: .\installer\build_installer.ps1 -Bundle"
    exit 1
}

# Get SHA256 hash for verification
$hash = Get-FileHash -Path $InstallerPath -Algorithm SHA256
Write-Host "Installer: $InstallerPath"
Write-Host "SHA256: $($hash.Hash)"

if (-not $SkipInstall) {
    # Install with elevated privileges using Start-Process with RunAs
    try {
        Write-Host "Installing Lycandrone Server..."
        
        # This will trigger UAC prompt if needed
        $process = Start-Process -FilePath $InstallerPath `
            -ArgumentList "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS", "/TASKS=firewall,installvcredist" `
            -Verb RunAs `
            -PassThru
        
        Write-Host "Installation process started with PID: $($process.Id)"
        
        # Wait for installation to complete
        $process.WaitForExit()
        Write-Host "Installation completed with exit code: $($process.ExitCode)"
        
        if ($process.ExitCode -ne 0) {
            Write-Host "ERROR: Installation failed" -ForegroundColor Red
            exit 1
        }
        
    } catch {
        Write-Host "ERROR during installation: $($_.Exception.Message)" -ForegroundColor Red
        exit 1
    }
} else {
    Write-Host "Skipping installation (--SkipInstall specified)"
}

# After installation, verify features exist
Write-Host "=== Verifying installed features ==="

$installDir = "${env:ProgramFiles}\Lycandrone"
$servicePath = Join-Path $installDir ".venv\pythonservice.exe"
$dashboardUrl = "http://localhost:8080"

if (Test-Path $servicePath) {
    Write-Host "[OK] Service executable found at $servicePath" -ForegroundColor Green
} else {
    Write-Host "[MISSING] Service executable NOT found at $servicePath" -ForegroundColor Red
}

# Check if required files exist
$requiredFiles = @(
    (Join-Path $installDir "frontend\static\js\pages\live.js"),
    (Join-Path $installDir "backend\app\audio.py"),
    (Join-Path $installDir "backend\app\streaming.py"),
    (Join-Path $installDir "backend\app\camera.py"),
    (Join-Path $installDir "backend\app\motion.py"),
    (Join-Path $installDir "backend\app\recording.py"),
    (Join-Path $installDir "config\config.json"),
    (Join-Path $installDir "service\laptopcctv_service.py")
)

$missingFiles = @()
foreach ($file in $requiredFiles) {
    if (Test-Path $file) {
        Write-Host "[OK] File found: $file" -ForegroundColor Green
    } else {
        Write-Host "[MISSING] File NOT found: $file" -ForegroundColor Red
        $missingFiles += $file
    }
}

# Check if service is running
try {
    $service = Get-Service -Name "LaptopCCTV" -ErrorAction Stop
    Write-Host "[OK] Service status: $($service.Status)" -ForegroundColor Green
    Write-Host "  Startup type: $($service.StartType)"
} catch {
    Write-Host "[ERROR] Service check failed: $($_.Exception.Message)" -ForegroundColor Red
}

# Check if service is listening on port
try {
    $tcpTest = Test-NetConnection -ComputerName "localhost" -Port 8080 -InformationLevel Quiet
    if ($tcpTest) {
        Write-Host "[OK] Dashboard port 8080 is accessible" -ForegroundColor Green
        
        # Try to hit health endpoint
        try {
            $response = Invoke-WebRequest -UseBasicParsing -Uri "http://localhost:8080/healthz" -TimeoutSec 5
            if ($response.StatusCode -eq 200) {
                Write-Host "[OK] Health check endpoint responding" -ForegroundColor Green
            } else {
                $sc = $response.StatusCode
                Write-Host "[WARN] Health check returned status $sc" -ForegroundColor Yellow
            }
        } catch {
            Write-Host "[WARN] Health check endpoint not yet ready" -ForegroundColor Yellow
        }
    } else {
        Write-Host "[ERROR] Dashboard port 8080 is NOT accessible" -ForegroundColor Red
    }
} catch {
    Write-Host "[WARN] Could not test dashboard port" -ForegroundColor Yellow
}

# Check install log
$logPath = "${env:ProgramData}\LaptopCCTV\logs\install.log"
if (Test-Path $logPath) {
    Write-Host "`n=== Last 20 lines of install log ==="
    Get-Content $logPath -Tail 20
}

Write-Host "`n=== Installation and verification complete ==="
if ($missingFiles.Count -gt 0) {
    Write-Host "[WARN] $($missingFiles.Count) required file(s) missing" -ForegroundColor Yellow
    exit 1
}
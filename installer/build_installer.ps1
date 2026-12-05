# Lycandrone Server - installer build helper
#
# Examples:
#   .\installer\build_installer.ps1                 # online dependency install at setup time
#   .\installer\build_installer.ps1 -Bundle         # include Python 3.12 + wheels (offline install)
#   .\installer\build_installer.ps1 -Bundle -Clean  # rebuild the dependency bundle
#   .\installer\build_installer.ps1 -Bundle -IncludeVCpp  # include VC++ redist
#
# Requirements:
#   * Inno Setup 6.3+ (https://jrsoftware.org/isdl.php)
#   * Python 3.12 virtual environment at .venv (for pytest and pip download)

[CmdletBinding()]
param(
    [string]$OutputDir = "",
    [switch]$Bundle,
    [switch]$Clean,
    [switch]$NoDownload,
    [switch]$SkipTests,
    [switch]$IncludeVCpp,
    [string]$PythonVersion = "3.12.10",
    [string]$InnoCompiler = ""
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$InstallerDir = $PSScriptRoot
$BuildDir = Join-Path $InstallerDir "build"
$WheelsDir = Join-Path $BuildDir "wheels"
$PythonInstaller = Join-Path $BuildDir "python-$PythonVersion-amd64.exe"
$VCppDir = Join-Path $BuildDir "vcredist"
if (-not $OutputDir) {
    $OutputDir = Join-Path $ProjectRoot "dist"
}

function Write-Step {
    param([string]$Message)
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Write-Warn {
    param([string]$Message)
    Write-Host "WARNING: $Message" -ForegroundColor Yellow
}

function Find-InnoCompiler {
    if ($InnoCompiler) {
        if (Test-Path -LiteralPath $InnoCompiler) { return (Resolve-Path -LiteralPath $InnoCompiler).Path }
        throw "ISCC.exe not found at $InnoCompiler"
    }
    $candidates = @(
        (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate) { return (Resolve-Path -LiteralPath $candidate).Path }
    }
    $command = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($command -and $command.Source) { return $command.Source }
    throw "Inno Setup 6 compiler (ISCC.exe) was not found. Install it from https://jrsoftware.org/isdl.php or pass -InnoCompiler."
}

function Invoke-Checked {
    param([string]$FilePath, [string[]]$Arguments, [string]$Description)
    Write-Step $Description
    & $FilePath @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Description failed with exit code $LASTEXITCODE"
    }
}

function Download-File {
    param([string]$Url, [string]$OutFile, [string]$Description)
    Write-Step $Description
    [System.Net.ServicePointManager]::SecurityProtocol = [System.Net.SecurityProtocolType]::Tls12
    try {
        Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $OutFile -ErrorAction Stop
    } catch {
        $errMsg = $_.Exception.Message
        throw ("Failed to download {0}: {1}" -f $Url, $errMsg)
    }
}

Write-Host "Lycandrone Server installer build" -ForegroundColor Green
Write-Host "Project root: $ProjectRoot"

if (-not (Test-Path -LiteralPath (Join-Path $ProjectRoot "backend\run.py"))) {
    throw "backend\run.py was not found. Run this script from the LaptopCCTV project."
}
if (-not (Test-Path -LiteralPath (Join-Path $ProjectRoot "frontend\templates\app.html"))) {
    throw "frontend\templates\app.html was not found."
}

$python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    $python = (Get-Command python -ErrorAction SilentlyContinue).Source
}
if (-not $python) {
    throw "Python was not found. Create .venv with backend\requirements.txt."
}

if (-not $SkipTests) {
    Invoke-Checked -FilePath $python -Description "Running tests" -Arguments @("-m", "pytest", "-q")
}

New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null

if ($Bundle) {
    New-Item -ItemType Directory -Force -Path $BuildDir | Out-Null
    if ($Clean) {
        Write-Step "Cleaning dependency bundle"
        if (Test-Path -LiteralPath $WheelsDir) { Remove-Item -LiteralPath $WheelsDir -Recurse -Force }
        if (Test-Path -LiteralPath $PythonInstaller) { Remove-Item -LiteralPath $PythonInstaller -Force }
        if (Test-Path -LiteralPath $VCppDir) { Remove-Item -LiteralPath $VCppDir -Recurse -Force }
    }
    if (-not $NoDownload) {
        if (-not (Test-Path -LiteralPath $PythonInstaller)) {
            $url = "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-amd64.exe"
            Download-File -Url $url -OutFile $PythonInstaller -Description "Downloading Python $PythonVersion"
        } else {
            Write-Host "Using existing $PythonInstaller"
        }
        New-Item -ItemType Directory -Force -Path $WheelsDir | Out-Null
        # WSDiscovery 2.1.x is published as an sdist only, and the 2.0.0 wheel
        # pulls in netifaces, which has no Python 3.12 wheel. Build a pure-Python
        # wheel first so the binary-only download below can resolve it locally.
        if (-not (Get-ChildItem -LiteralPath $WheelsDir -Filter "wsdiscovery-2.1*.whl" -ErrorAction SilentlyContinue)) {
            Invoke-Checked -FilePath $python -Description "Building WSDiscovery wheel" -Arguments @(
                "-m", "pip", "wheel",
                "--disable-pip-version-check",
                "--no-deps",
                "--wheel-dir", $WheelsDir,
                "WSDiscovery==2.1.2"
            )
        }
        Invoke-Checked -FilePath $python -Description "Downloading Windows wheels for Python 3.12" -Arguments @(
            "-m", "pip", "download",
            "--disable-pip-version-check",
            "--only-binary=:all:",
            "--python-version", "3.12",
            "--implementation", "cp",
            "--abi", "cp312",
            "--platform", "win_amd64",
            "--find-links", $WheelsDir,
            "-d", $WheelsDir,
            "-r", (Join-Path $ProjectRoot "backend\requirements-runtime.txt")
        )
        
        if ($IncludeVCpp) {
            New-Item -ItemType Directory -Force -Path $VCppDir | Out-Null
            # Visual C++ Redistributable 2015-2022 (x64)
            $vcppUrl = "https://aka.ms/vs/17/release/vc_redist.x64.exe"
            $vcppPath = Join-Path $VCppDir "vc_redist.x64.exe"
            if (-not (Test-Path -LiteralPath $vcppPath)) {
                Download-File -Url $vcppUrl -OutFile $vcppPath -Description "Downloading Visual C++ Redistributable"
            } else {
                Write-Host "Using existing VC++ redistributable"
            }
        }
    } else {
        Write-Host "NoDownload specified; using existing bundle files only."
    }
    if (-not (Test-Path -LiteralPath $PythonInstaller)) {
        throw "Bundled Python installer is missing: $PythonInstaller"
    }
    $wheelCount = @(Get-ChildItem -LiteralPath $WheelsDir -Filter *.whl -ErrorAction SilentlyContinue).Count
    if ($wheelCount -eq 0) {
        throw "No wheels were found in $WheelsDir. Run without -NoDownload or download wheels first."
    }
    Write-Host "Bundled Python: $PythonInstaller"
    Write-Host "Bundled wheels: $wheelCount files in $WheelsDir"
    if ($IncludeVCpp -and (Test-Path -LiteralPath $VCppDir)) {
        $vcppCount = @(Get-ChildItem -LiteralPath $VCppDir -Filter *.exe -ErrorAction SilentlyContinue).Count
        Write-Host "Bundled VC++ redist: $vcppCount file(s) in $VCppDir"
    }
}

$iscc = Find-InnoCompiler
Write-Step "Compiling installer with $iscc"
& $iscc "/Qp" "/DSourceRoot=$ProjectRoot" "/DOutputDir=$OutputDir" (Join-Path $InstallerDir "LaptopCCTV.iss")
if ($LASTEXITCODE -ne 0) {
    throw "Inno Setup compilation failed with exit code $LASTEXITCODE"
}

$setup = Join-Path $OutputDir "Lycandrone-Server-Setup-3.0.0.exe"
if (-not (Test-Path -LiteralPath $setup)) {
    $setup = Get-ChildItem -LiteralPath $OutputDir -Filter "Lycandrone-Server-Setup-*.exe" |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $setup) {
    throw "The installer was not produced in $OutputDir"
}
$size = [math]::Round((Get-Item -LiteralPath $setup).Length / 1MB, 1)
$setupName = Split-Path -Leaf $setup
$hash = (Get-FileHash -LiteralPath $setup -Algorithm SHA256).Hash
$sumsPath = Join-Path $OutputDir "SHA256SUMS.txt"
$sums = @()
if (Test-Path -LiteralPath $sumsPath) {
    $sums = @(Get-Content -LiteralPath $sumsPath | Where-Object { $_ -and ($_ -notmatch "\s$([regex]::Escape($setupName))$") })
}
$sums += "$hash  $setupName"
Set-Content -LiteralPath $sumsPath -Value $sums -Encoding ascii
Write-Host ""
Write-Host "Installer ready: $setup ($size MB)" -ForegroundColor Green
Write-Host "SHA-256: $hash"
Write-Host "Checksums: $sumsPath"

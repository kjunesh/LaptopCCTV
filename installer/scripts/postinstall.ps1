# Lycandrone Server - post-install configuration
#
# Called by the Inno Setup installer after files have been copied.  It creates
# the virtual environment, installs Python dependencies, configures the data
# directory, registers the Windows service, opens the firewall and (for an
# interactive install) opens the first-run setup wizard.
#
# Manual use (elevated PowerShell):
#   .\installer\scripts\postinstall.ps1 -InstallDir "C:\Program Files\Lycandrone" `
#       -DataDir "C:\ProgramData\LaptopCCTV" -Interactive

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$InstallDir,
    [string]$DataDir = "$env:ProgramData\LaptopCCTV",
    [int]$Port = 8080,
    [string]$BundleDir = "",
    [string]$PythonInstaller = "",
    [switch]$Firewall,
    [switch]$Interactive,
    [switch]$Offline,
    [switch]$InstallVCpp,
    [string]$ServiceName = "LaptopCCTV"
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

function Write-Log {
    param([string]$Message, [string]$Level = "INFO")
    $line = "[{0}] {1,-7} {2}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Level, $Message
    Write-Host $line
    try {
        $logDir = Join-Path $script:DataDir "logs"
        New-Item -ItemType Directory -Force -Path $logDir | Out-Null
        Add-Content -Path (Join-Path $logDir "install.log") -Value $line -Encoding UTF8
    } catch {
        # Installation must continue even if the log cannot be written.
    }
}

function Test-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-Python312 {
    $candidates = New-Object System.Collections.Generic.List[string]
    if ($env:LAPTOP_CCTV_PYTHON) {
        $candidates.Add($env:LAPTOP_CCTV_PYTHON)
    }
    $launcher = Get-Command py -ErrorAction SilentlyContinue
    if ($launcher) {
        try {
            $path = & py -3.12 -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $path) { $candidates.Add($path.Trim()) }
        } catch { }
    }
    foreach ($name in @("python", "python3.12")) {
        $command = Get-Command $name -ErrorAction SilentlyContinue
        if ($command -and $command.Source) { $candidates.Add($command.Source) }
    }
    $candidates.Add((Join-Path $env:ProgramFiles "Python312\python.exe"))
    if ($env:LOCALAPPDATA) {
        $candidates.Add((Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"))
    }
    $seen = @{}
    foreach ($candidate in $candidates) {
        if (-not $candidate -or $seen.ContainsKey($candidate)) { continue }
        $seen[$candidate] = $true
        if (-not (Test-Path -LiteralPath $candidate)) { continue }
        try {
            $version = & $candidate -c "import sys; print('{0}.{1}'.format(*sys.version_info[:2]))" 2>$null
            if ($LASTEXITCODE -eq 0 -and $version.Trim() -eq "3.12") {
                return (Resolve-Path -LiteralPath $candidate).Path
            }
        } catch { }
    }
    return $null
}

function Invoke-Native {
    param([string]$FilePath, [string[]]$Arguments, [string]$Description)
    Write-Log "$Description"
    $output = & $FilePath @Arguments 2>&1
    $exitCode = $LASTEXITCODE
    foreach ($line in @($output)) {
        if ($null -ne $line -and "$line".Trim()) { Write-Log ("  " + "$line") }
    }
    if ($exitCode -ne 0) {
        throw "$Description failed with exit code $exitCode"
    }
}

function Remove-ExistingService {
    $sc = Join-Path $env:SystemRoot "System32\sc.exe"
    & $sc query $ServiceName *> $null
    if ($LASTEXITCODE -ne 0) {
        return
    }
    Write-Log "Stopping existing $ServiceName service"
    & $sc stop $ServiceName *> $null
    for ($i = 0; $i -lt 40; $i++) {
        $query = & $sc query $ServiceName 2>$null
        if ($LASTEXITCODE -ne 0 -or ($query -match "STOPPED")) { break }
        Start-Sleep -Milliseconds 500
    }
    Write-Log "Removing existing service registration"
    & $sc delete $ServiceName *> $null
    for ($i = 0; $i -lt 40; $i++) {
        & $sc query $ServiceName *> $null
        if ($LASTEXITCODE -ne 0) { return }
        Start-Sleep -Milliseconds 500
    }
    Write-Log "The old service is still marked for deletion; continuing anyway" "WARN"
}

function Install-Dependencies {
    param([string]$VenvPython)
    $requirements = Join-Path $InstallDir "backend\requirements-runtime.txt"
    if (-not (Test-Path -LiteralPath $requirements)) {
        throw "Requirements file not found: $requirements"
    }
    $wheels = if ($BundleDir) { Join-Path $BundleDir "wheels" } else { "" }
    $hasWheels = $false
    if ($wheels -and (Test-Path -LiteralPath $wheels)) {
        $hasWheels = @(Get-ChildItem -LiteralPath $wheels -Filter *.whl -ErrorAction SilentlyContinue).Count -gt 0
    }
    if ($hasWheels) {
        Write-Log "Installing dependencies from bundled wheels"
        try {
            Invoke-Native -FilePath $VenvPython -Description "pip (offline wheels)" -Arguments @(
                "-m", "pip", "install", "--disable-pip-version-check", "--no-index",
                "--find-links", $wheels, "-r", $requirements
            )
            return
        } catch {
            if ($Offline) { throw }
            Write-Log "Bundled wheel install failed; falling back to PyPI" "WARN"
        }
    }
    if ($Offline) {
        throw "Offline installation requested but no usable wheel bundle was found."
    }
    Invoke-Native -FilePath $VenvPython -Description "pip (PyPI)" -Arguments @(
        "-m", "pip", "install", "--disable-pip-version-check", "-r", $requirements
    )
}

function Write-Utf8NoBom {
    param([string]$Path, [string]$Content)
    $encoding = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Content, $encoding)
}

function Configure-Files {
    $configDir = Join-Path $InstallDir "config"
    New-Item -ItemType Directory -Force -Path $configDir | Out-Null
    New-Item -ItemType Directory -Force -Path $script:DataDir | Out-Null
    $configPath = Join-Path $configDir "config.json"
    $examplePath = Join-Path $configDir "config.json.example"
    if (-not (Test-Path -LiteralPath $configPath)) {
        if (Test-Path -LiteralPath $examplePath) {
            Copy-Item -LiteralPath $examplePath -Destination $configPath
        } else {
            Write-Utf8NoBom -Path $configPath -Content (@{
                host = "0.0.0.0"
                port = $Port
                data_dir = ""
                database_url = ""
                log_level = "INFO"
                trust_proxy = $false
                public_url = ""
                allowed_hosts = @("*")
                tls = @{ enabled = $false; certfile = ""; keyfile = "" }
            } | ConvertTo-Json -Depth 10)
        }
    }
    $config = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
    if (-not $config.data_dir) {
        $config.data_dir = $DataDir
    }
    if (-not $config.port) {
        $config.port = $Port
    }
    $script:EffectivePort = [int]$config.port
    $script:EffectiveDataDir = [string]$config.data_dir
    if (-not [System.IO.Path]::IsPathRooted($script:EffectiveDataDir)) {
        $script:EffectiveDataDir = Join-Path $InstallDir $script:EffectiveDataDir
    }
    New-Item -ItemType Directory -Force -Path $script:EffectiveDataDir | Out-Null
    Write-Utf8NoBom -Path $configPath -Content ($config | ConvertTo-Json -Depth 10)
    Write-Log "Configuration: $configPath"
    Write-Log "Data directory: $script:EffectiveDataDir"
    Write-Log "Dashboard port: $script:EffectivePort"
}

function Add-FirewallRule {
    $ruleName = "Lycandrone Server (TCP $script:EffectivePort)"
    try {
        Get-NetFirewallRule -DisplayName "Laptop CCTV Server*" -ErrorAction SilentlyContinue |
            Remove-NetFirewallRule -ErrorAction SilentlyContinue
        Get-NetFirewallRule -DisplayName "Lycandrone Server*" -ErrorAction SilentlyContinue |
            Remove-NetFirewallRule -ErrorAction SilentlyContinue
        New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Action Allow `
            -Protocol TCP -LocalPort $script:EffectivePort -Profile Domain,Private | Out-Null
        Write-Log "Windows Firewall rule created: $ruleName (Domain, Private)"
    } catch {
        Write-Log "Could not create the firewall rule: $($_.Exception.Message)" "WARN"
    }
}

function Install-VCppRedist {
    if (-not $InstallVCpp) { return }
    $vcppDir = Join-Path $BundleDir "vcredist"
    $vcppExe = Join-Path $vcppDir "vc_redist.x64.exe"
    if (-not (Test-Path -LiteralPath $vcppExe)) {
        Write-Log "VC++ redistributable not found in bundle, skipping" "WARN"
        return
    }
    Write-Log "Installing Visual C++ Redistributable"
    try {
        $process = Start-Process -FilePath $vcppExe -ArgumentList "/install", "/quiet", "/norestart" -Wait -PassThru
        if ($process.ExitCode -notin @(0, 3010)) {
            Write-Log "VC++ redistributable install returned exit code $($process.ExitCode)" "WARN"
        } else {
            Write-Log "Visual C++ Redistributable installed successfully"
        }
    } catch {
        Write-Log "Failed to install VC++ redistributable: $($_.Exception.Message)" "WARN"
    }
}

function Set-ServiceEnvironment {
    param([string]$VenvPython)
    $serviceKey = "HKLM:\SYSTEM\CurrentControlSet\Services\$ServiceName"
    $sitePackages = Join-Path $InstallDir ".venv\Lib\site-packages"
    $pythonPath = [string]::Join(";", @(
        $sitePackages,
        (Join-Path $sitePackages "win32"),
        (Join-Path $sitePackages "win32\lib"),
        (Join-Path $sitePackages "pythonwin")
    ))
    $basePython = ""
    try {
        $basePython = (& $VenvPython -c "import sys; print(sys.base_prefix)" 2>$null | Select-Object -First 1).Trim()
    } catch { }
    $machinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $servicePathParts = @(
        (Join-Path $sitePackages "pywin32_system32"),
        $basePython,
        $machinePath
    ) | Where-Object { $_ }
    $servicePath = [string]::Join(";", $servicePathParts)
    $values = @("PYTHONPATH=$pythonPath")
    if ($servicePath) {
        $values += "PATH=$servicePath"
    }
    New-ItemProperty -Path $serviceKey -Name Environment -Value $values `
        -PropertyType MultiString -Force | Out-Null
    Write-Log "Configured the service Python environment"
}

function Register-Service {
    param([string]$VenvPython)
    $serviceScript = Join-Path $InstallDir "service\laptopcctv_service.py"
    if (-not (Test-Path -LiteralPath $serviceScript)) {
        throw "Service host not found: $serviceScript"
    }
    $serviceHost = Join-Path $InstallDir ".venv\pythonservice.exe"
    $bundledServiceHost = Join-Path $InstallDir ".venv\Lib\site-packages\win32\pythonservice.exe"
    if (-not (Test-Path -LiteralPath $serviceHost) -and (Test-Path -LiteralPath $bundledServiceHost)) {
        Copy-Item -LiteralPath $bundledServiceHost -Destination $serviceHost -Force
        Write-Log "Prepared the pywin32 service host"
    }
    if (-not (Test-Path -LiteralPath $serviceHost)) {
        throw "pywin32 service host not found under $InstallDir\.venv"
    }
    Invoke-Native -FilePath $VenvPython -Description "Registering Windows service" -Arguments @(
        $serviceScript, "--startup", "auto", "install"
    )
    Set-ServiceEnvironment -VenvPython $VenvPython
    $sc = Join-Path $env:SystemRoot "System32\sc.exe"
    & $sc failure $ServiceName reset= 86400 actions= restart/5000/restart/15000/restart/60000 *> $null
    Invoke-Native -FilePath $VenvPython -Description "Starting Windows service" -Arguments @(
        $serviceScript, "--wait", "30", "start"
    )
}

function Test-Health {
    if ($script:EffectivePort -lt 1 -or $script:EffectivePort -gt 65535) {
        throw "Invalid dashboard port: $($script:EffectivePort)"
    }
    $tlsEnabled = $false
    try {
        $cfg = Get-Content -LiteralPath (Join-Path $InstallDir "config\config.json") -Raw | ConvertFrom-Json
        $tlsEnabled = [bool]$cfg.tls.enabled
    } catch { }
    $scheme = if ($tlsEnabled) { "https" } else { "http" }
    $base = "${scheme}://127.0.0.1:$($script:EffectivePort)"
    if ($tlsEnabled) {
        [System.Net.ServicePointManager]::ServerCertificateValidationCallback = { $true }
    }
    [System.Net.ServicePointManager]::SecurityProtocol = [System.Net.SecurityProtocolType]::Tls12
    for ($i = 0; $i -lt 45; $i++) {
        try {
            $response = Invoke-WebRequest -UseBasicParsing -Uri "$base/healthz" -TimeoutSec 2
            if ($response.StatusCode -eq 200) {
                Write-Log "Health check passed: $base/healthz"
                $script:BaseUrl = $base
                return
            }
        } catch { }
        Start-Sleep -Seconds 1
    }
    $logPath = Join-Path $script:EffectiveDataDir "logs\app.log"
    if (Test-Path -LiteralPath $logPath) {
        Write-Log "Last application log lines:" "ERROR"
        Get-Content -LiteralPath $logPath -Tail 25 | ForEach-Object { Write-Log "  $_" "ERROR" }
    }
    throw "The service did not become healthy at $base/healthz within 45 seconds."
}

function Write-DashboardShortcut {
    $icon = Join-Path $InstallDir "frontend\static\img\favicon.ico"
    $lines = @(
        "[InternetShortcut]",
        "URL=$($script:BaseUrl)/"
    )
    if (Test-Path -LiteralPath $icon) {
        $lines += "IconFile=$icon"
        $lines += "IconIndex=0"
    }
    Write-Utf8NoBom -Path (Join-Path $InstallDir "LaptopCCTV.url") -Content (($lines -join "`r`n") + "`r`n")
}

function Get-SetupRequired {
    param([string]$BaseUrl)
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri "$BaseUrl/api/setup/info" -TimeoutSec 5
        if ($response.StatusCode -eq 200) {
            $info = $response.Content | ConvertFrom-Json
            if ($null -ne $info.setup_required) {
                return [bool]$info.setup_required
            }
        }
    } catch {
        Write-Log "Could not read the server setup state: $($_.Exception.Message)" "WARN"
    }
    return $null
}

function Show-SetupInformation {
    $tokenPath = Join-Path $script:EffectiveDataDir "config\setup_token.txt"
    # Decide from the running server, not from the token file.  A stale token
    # left by an earlier install used to send users to /setup and produce an
    # "invalid setup token" error even though an administrator already existed.
    $setupRequired = Get-SetupRequired -BaseUrl $script:BaseUrl
    if ($null -eq $setupRequired) {
        $setupRequired = Test-Path -LiteralPath $tokenPath
    }

    $token = ""
    if ($setupRequired) {
        # /api/setup/info creates the token eagerly when setup is required.
        if (Test-Path -LiteralPath $tokenPath) {
            $token = (Get-Content -LiteralPath $tokenPath -Raw).Trim()
        }
    } elseif (Test-Path -LiteralPath $tokenPath) {
        # Setup is already complete.  Remove a leftover token so it cannot be
        # shown or reused after a reinstall.
        Remove-Item -LiteralPath $tokenPath -Force -ErrorAction SilentlyContinue
        Write-Log "Removed stale setup token from a previous installation"
    }

    if (-not $setupRequired) {
        $target = "$($script:BaseUrl)/login"
    } elseif ($token) {
        $target = "$($script:BaseUrl)/setup"
    } else {
        # The server is reachable but no token could be read.  Do not send the
        # user to a wizard that cannot validate them.
        $target = "$($script:BaseUrl)/login"
        Write-Log "Setup is required but the token file is missing; open /setup after checking $tokenPath" "WARN"
    }

    $infoPath = Join-Path $script:EffectiveDataDir "install-info.txt"
    $info = @(
        "Lycandrone Server",
        "Dashboard: $($script:BaseUrl)/",
        "Setup wizard: $target",
        "Setup required: $setupRequired",
        "Setup token file: $tokenPath",
        "Service name: $ServiceName",
        "Installed: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
    ) -join "`r`n"
    Write-Utf8NoBom -Path $infoPath -Content ($info + "`r`n")

    if (-not $Interactive) {
        Write-Log "Open $target to finish setup. The setup token is in $tokenPath"
        return
    }

    $message = "Lycandrone Server is installed and running.`r`n`r`n"
    $message += "Dashboard: $($script:BaseUrl)/`r`n"
    if ($setupRequired -and $token) {
        $message += "`r`nFirst-run setup token:`r`n$token`r`n`r`n"
        $message += "The setup wizard will open in your browser. Keep this token private.`r`n"
    } else {
        $message += "`r`nAn administrator account already exists. Sign in with your existing credentials.`r`n"
    }
    try {
        $shell = New-Object -ComObject WScript.Shell
        $null = $shell.Popup($message, 0, "Lycandrone Server", 64)
    } catch {
        Write-Log "Could not display the setup message: $($_.Exception.Message)" "WARN"
    }
    try {
        # Explorer launches the default browser without inheriting the elevated token.
        Start-Process -FilePath "explorer.exe" -ArgumentList $target
    } catch {
        Write-Log "Could not open the browser automatically. Open $target manually." "WARN"
    }
}

# -------------------------------------------------------------------- main
$script:DataDir = $DataDir
$script:EffectiveDataDir = $DataDir
$script:EffectivePort = $Port
$script:BaseUrl = "http://127.0.0.1:$Port"
$script:Failure = $null

try {
    Write-Log "Lycandrone Server post-install started"
    Write-Log "Install directory: $InstallDir"
    if (-not (Test-Administrator)) {
        throw "The post-install step must run elevated."
    }
    if (-not (Test-Path -LiteralPath (Join-Path $InstallDir "backend\run.py"))) {
        throw "The application files are missing from $InstallDir"
    }

    $venvPython = Join-Path $InstallDir ".venv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $venvPython)) {
        $python = Get-Python312
        if (-not $python -and $PythonInstaller -and (Test-Path -LiteralPath $PythonInstaller)) {
            Write-Log "Installing Python 3.12 from the bundled installer"
            & $PythonInstaller /quiet InstallAllUsers=1 PrependPath=1 Include_test=0 Include_launcher=1 Shortcuts=0
            $pythonExitCode = $LASTEXITCODE
            # 3010 means success but a reboot is required.
            if ($pythonExitCode -notin @(0, 3010)) {
                throw "Python 3.12 installation failed with exit code $pythonExitCode"
            }
            Write-Log "Waiting for Python 3.12 to become available"
            for ($attempt = 0; $attempt -lt 30 -and -not $python; $attempt++) {
                Start-Sleep -Seconds 2
                $python = Get-Python312
            }
        }
        if (-not $python) {
            throw "Python 3.12 was not found. Install Python 3.12 (64-bit) or use the bundled installer build."
        }
        Write-Log "Creating virtual environment with $python"
        Invoke-Native -FilePath $python -Description "python -m venv" -Arguments @("-m", "venv", (Join-Path $InstallDir ".venv"))
        if (-not (Test-Path -LiteralPath $venvPython)) {
            throw "The virtual environment was not created at $venvPython"
        }
    } else {
        Write-Log "Using existing virtual environment: $venvPython"
    }

    # Stop the old service before replacing package files in .venv.
    Remove-ExistingService
    Install-Dependencies -VenvPython $venvPython
    Configure-Files
    if ($Firewall) {
        Add-FirewallRule
    }
    Install-VCppRedist
    Register-Service -VenvPython $venvPython
    Test-Health
    Write-DashboardShortcut
    Show-SetupInformation
    Write-Log "Post-install completed successfully"
} catch {
    $script:Failure = $_
    Write-Log "POST-INSTALL FAILED: $($_.Exception.Message)" "ERROR"
    if ($Interactive) {
        try {
            $shell = New-Object -ComObject WScript.Shell
            $null = $shell.Popup(
                "Lycandrone Server setup did not finish.`r`n`r`n$($_.Exception.Message)`r`n`r`nSee $script:EffectiveDataDir\logs\install.log for details.",
                0, "Lycandrone Server", 16
            )
        } catch { }
    }
} finally {
    if ($script:Failure) { exit 1 }
}

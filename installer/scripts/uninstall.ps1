# Lycandrone Server - uninstall helper
#
# Stops and removes the Windows service and firewall rule before Inno Setup
# deletes the application files.  Recordings, the database and logs under the
# data directory are kept unless -RemoveData is supplied.

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$InstallDir,
    [string]$DataDir = "$env:ProgramData\LaptopCCTV",
    [string]$ServiceName = "LaptopCCTV",
    [switch]$RemoveData
)

$ErrorActionPreference = "Continue"
$logDir = Join-Path $DataDir "logs"
try { New-Item -ItemType Directory -Force -Path $logDir | Out-Null } catch { }
$logPath = Join-Path $logDir "uninstall.log"

function Write-Log {
    param([string]$Message)
    $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Write-Host $line
    try { Add-Content -LiteralPath $logPath -Value $line -Encoding UTF8 } catch { }
}

$sc = Join-Path $env:SystemRoot "System32\sc.exe"

Write-Log "Stopping $ServiceName service"
& $sc stop $ServiceName *> $null
for ($i = 0; $i -lt 40; $i++) {
    $query = & $sc query $ServiceName 2>$null
    if ($LASTEXITCODE -ne 0 -or ($query -match "STOPPED")) { break }
    Start-Sleep -Milliseconds 500
}

Write-Log "Removing $ServiceName service registration"
& $sc delete $ServiceName *> $null
for ($i = 0; $i -lt 40; $i++) {
    & $sc query $ServiceName *> $null
    if ($LASTEXITCODE -ne 0) { break }
    Start-Sleep -Milliseconds 500
}

Write-Log "Removing Windows Firewall rules"
try {
    Get-NetFirewallRule -DisplayName "Laptop CCTV Server*" -ErrorAction SilentlyContinue |
        Remove-NetFirewallRule -ErrorAction SilentlyContinue
    Get-NetFirewallRule -DisplayName "Lycandrone Server*" -ErrorAction SilentlyContinue |
        Remove-NetFirewallRule -ErrorAction SilentlyContinue
} catch {
    Write-Log "Could not remove firewall rules: $($_.Exception.Message)"
}

if ($RemoveData) {
    $resolved = [System.IO.Path]::GetFullPath($DataDir)
    $protected = @(
        [System.IO.Path]::GetPathRoot($resolved),
        $env:ProgramFiles,
        $env:ProgramData,
        $env:SystemRoot
    )
    if ($protected -contains $resolved -or $resolved.TrimEnd('\') -match '^[A-Za-z]:$') {
        Write-Log "Refusing to remove unsafe data path: $resolved"
    } else {
        Write-Log "Removing data directory: $resolved"
        Remove-Item -LiteralPath $resolved -Recurse -Force -ErrorAction SilentlyContinue
    }
} else {
    Write-Log "Keeping data directory: $DataDir"
}

Write-Log "Uninstall helper finished"
exit 0

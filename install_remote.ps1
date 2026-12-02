# Script to install Lycandrone Server on remote machine with admin privileges
# Usage: .\install_remote.ps1 [-InstallerPath <path>] [-TargetMachine <name>] [-Credential <pscredential>]
#   -InstallerPath: Path to the installer .exe (default: dist\Lycandrone-Server-Setup-1.2.0.exe relative to script)
#   -TargetMachine: Target machine name for remote installation (uses Invoke-Command)
#   -Credential: PSCredential for remote machine

[CmdletBinding()]
param(
    [string]$InstallerPath = "",
    [string]$TargetMachine = "",
    [System.Management.Automation.PSCredential]$Credential = $null
)

$ErrorActionPreference = 'Continue'

Write-Host "Starting Lycandrone Server installation..."

# Determine the installer path
if (-not $InstallerPath) {
    $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
    $InstallerPath = Join-Path $scriptDir "dist\Lycandrone-Server-Setup-1.2.0.exe"
}

$InstallerPath = (Resolve-Path -LiteralPath $InstallerPath -ErrorAction SilentlyContinue).Path
if (-not $InstallerPath -or -not (Test-Path -LiteralPath $InstallerPath)) {
    Write-Host "ERROR: Installer not found at $InstallerPath"
    Write-Host "Build the installer first with: .\installer\build_installer.ps1 -Bundle"
    exit 1
}

# Get SHA256 hash for verification
$hash = Get-FileHash -Path $InstallerPath -Algorithm SHA256
Write-Host "Installer: $InstallerPath"
Write-Host "SHA256: $($hash.Hash)"

# Copy to a shared location if installing remotely
if ($TargetMachine) {
    $remotePath = "C:\Temp\Lycandrone-Server-Setup-1.2.0.exe"
    $session = $null
    try {
        if ($Credential) {
            $session = New-PSSession -ComputerName $TargetMachine -Credential $Credential -ErrorAction Stop
        } else {
            $session = New-PSSession -ComputerName $TargetMachine -ErrorAction Stop
        }
        Write-Host "Copying installer to $TargetMachine..."
        Copy-Item -Path $InstallerPath -Destination $remotePath -ToSession $session -Force
        
        Write-Host "Installing on $TargetMachine..."
        $scriptBlock = {
            param($installerPath)
            $process = Start-Process -FilePath $installerPath `
                -ArgumentList "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS", "/TASKS=firewall,installvcredist" `
                -Verb RunAs -PassThru -Wait
            return $process.ExitCode
        }
        $exitCode = Invoke-Command -Session $session -ScriptBlock $scriptBlock -ArgumentList $remotePath
        Write-Host "Installation completed with exit code: $exitCode"
        
        if ($exitCode -ne 0) {
            Write-Host "ERROR: Installation failed on $TargetMachine" -ForegroundColor Red
            exit 1
        }
        
        # Verify installation
        $verifyScript = {
            $service = Get-Service -Name "LaptopCCTV" -ErrorAction SilentlyContinue
            if ($service) {
                return @{ Status = $service.Status; StartType = $service.StartType }
            }
            return $null
        }
        $result = Invoke-Command -Session $session -ScriptBlock $verifyScript
        if ($result) {
            Write-Host "Service status: $($result.Status), Startup: $($result.StartType)"
        } else {
            Write-Host "WARNING: Service not found after installation" -ForegroundColor Yellow
        }
        
    } catch {
        Write-Host "ERROR: $($_.Exception.Message)" -ForegroundColor Red
        exit 1
    } finally {
        if ($session) { Remove-PSSession -Session $session }
    }
} else {
    # Local installation
    try {
        Write-Host "Installing locally..."
        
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
}

Write-Host "Installation process completed successfully." -ForegroundColor Green
# Build a deployable Lycan Guard bundle from a working installation.
#
#   .\package-guard.ps1
#   .\package-guard.ps1 -SourceRoot C:\LycanGuard -OutputDir D:\guard-package
#   .\package-guard.ps1 -SkipModels          # code only, models copied manually
#
# The bundle contains the guard code, the WhatsApp bridge source, the local
# llama.cpp runtime and the AI models. It deliberately excludes secrets and
# personal data: .env, WhatsApp sessions, bridge config, reference photos,
# logs and the .lycan data folder.
#
# Output: <OutputDir>\LycanGuard\  plus  LycanGuard-Setup.zip
#         and MANIFEST.json / SHA256SUMS.txt inside the bundle.

[CmdletBinding()]
param(
    [string]$SourceRoot = 'C:\LycanGuard',
    [string]$OutputDir = '',
    [string]$AddonDir = '',
    [string]$GuidePath = '',
    [switch]$SkipModels,
    [switch]$NoArchive
)

$ErrorActionPreference = 'Stop'

if (-not $OutputDir) { $OutputDir = Join-Path $SourceRoot 'dist\guard-package' }
if (-not $AddonDir) { $AddonDir = Join-Path $PSScriptRoot 'guard' }

$ModelFiles = @(
    'qwen2.5-0.5b-instruct-q4_k_m.gguf',
    'SmolVLM2-500M-Video-Instruct-Q8_0.gguf',
    'mmproj-SmolVLM2-500M-Video-Instruct-Q8_0.gguf',
    'yamnet.tflite',
    'mobilenet_v3_small.tflite'
)

function Write-Ok([string]$Message) { Write-Host "  ok   $Message" -ForegroundColor Green }
function Write-Warn2([string]$Message) { Write-Host "  warn $Message" -ForegroundColor Yellow }

function Copy-Tree {
    param(
        [string]$Source,
        [string]$Destination,
        [string[]]$ExcludeDirs = @(),
        [string[]]$ExcludeFiles = @()
    )
    if (-not (Test-Path -LiteralPath $Source)) { throw "missing source: $Source" }
    New-Item -ItemType Directory -Path $Destination -Force | Out-Null
    Get-ChildItem -LiteralPath $Source -Recurse -File -Force | ForEach-Object {
        $relative = $_.FullName.Substring($Source.Length).TrimStart('\')
        $skip = $false
        foreach ($dir in $ExcludeDirs) {
            if ($relative -like "$dir\*") { $skip = $true }
        }
        foreach ($pattern in $ExcludeFiles) {
            if ((Split-Path -Leaf $relative) -like $pattern) { $skip = $true }
        }
        if ($skip) { return }
        $target = Join-Path $Destination $relative
        $parent = Split-Path -Parent $target
        if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
        Copy-Item -LiteralPath $_.FullName -Destination $target -Force
    }
}

function Resolve-Guide {
    if ($GuidePath) { return $GuidePath }
    foreach ($candidate in @(
        (Join-Path $AddonDir 'INSTALL-GUARD.md'),
        (Join-Path $AddonDir '..\..\docs\INSTALL-GUARD.md')
    )) {
        if (Test-Path -LiteralPath $candidate) { return (Resolve-Path -LiteralPath $candidate).Path }
    }
    return ''
}

if (-not (Test-Path -LiteralPath (Join-Path $SourceRoot 'lycan\guard.py'))) {
    throw "$SourceRoot does not look like a Lycan installation (lycan\guard.py missing)"
}

$staging = Join-Path $OutputDir 'LycanGuard'
Write-Host "Packaging Lycan Guard from $SourceRoot" -ForegroundColor Cyan
Write-Host "Output: $OutputDir"

if (Test-Path -LiteralPath $staging) { Remove-Item -LiteralPath $staging -Recurse -Force }
New-Item -ItemType Directory -Path $staging -Force | Out-Null

Write-Host '-> guard code'
Copy-Tree -Source (Join-Path $SourceRoot 'lycan') -Destination (Join-Path $staging 'lycan') `
    -ExcludeDirs @('__pycache__') -ExcludeFiles @('*.pyc', '*.pyo')

Write-Host '-> packaging scripts'
Copy-Tree -Source (Join-Path $SourceRoot 'packaging') -Destination (Join-Path $staging 'packaging') `
    -ExcludeDirs @('__pycache__') -ExcludeFiles @('*.pyc')
$bridgeConfig = Join-Path $staging 'packaging\whatsapp-bridge\config.json'
if (Test-Path -LiteralPath $bridgeConfig) {
    Move-Item -LiteralPath $bridgeConfig -Destination (Join-Path $staging 'packaging\whatsapp-bridge\config.example.json') -Force
}

Write-Host '-> requirements'
Copy-Item -LiteralPath (Join-Path $SourceRoot 'requirements-guard.txt') -Destination (Join-Path $staging 'requirements-guard.txt') -Force

Write-Host '-> local llama.cpp runtime'
Copy-Tree -Source (Join-Path $SourceRoot 'tools\llama.cpp') -Destination (Join-Path $staging 'tools\llama.cpp')

if ($SkipModels) {
    Write-Warn2 'models skipped (-SkipModels); copy the GGUF/TFLITE files into models\ manually'
} else {
    Write-Host '-> AI models'
    New-Item -ItemType Directory -Path (Join-Path $staging 'models') -Force | Out-Null
    foreach ($model in $ModelFiles) {
        $from = Join-Path $SourceRoot "models\$model"
        if (Test-Path -LiteralPath $from) {
            Copy-Item -LiteralPath $from -Destination (Join-Path $staging "models\$model") -Force
            Write-Ok $model
        } else {
            Write-Warn2 "missing model: $from"
        }
    }
}

Write-Host '-> setup files'
Copy-Item -LiteralPath (Join-Path $AddonDir 'setup-guard.ps1') -Destination (Join-Path $staging 'setup-guard.ps1') -Force
Copy-Item -LiteralPath (Join-Path $AddonDir '.env.guard.example') -Destination (Join-Path $staging 'env.guard.example') -Force
$guide = Resolve-Guide
if ($guide) {
    Copy-Item -LiteralPath $guide -Destination (Join-Path $staging 'INSTALL-GUARD.md') -Force
    Write-Ok 'INSTALL-GUARD.md'
} else {
    Write-Warn2 'INSTALL-GUARD.md not found; bundle will not include the guide'
}

Write-Host '-> manifest and checksums'
$files = Get-ChildItem -LiteralPath $staging -Recurse -File | Sort-Object FullName
$entries = @()
$sumLines = @()
$total = 0
foreach ($file in $files) {
    $relative = $file.FullName.Substring($staging.Length).TrimStart('\') -replace '\\', '/'
    $hash = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash
    $entries += [ordered]@{ path = $relative; bytes = $file.Length; sha256 = $hash }
    $sumLines += "$hash  $relative"
    $total += $file.Length
}
$manifest = [ordered]@{
    bundle = 'Lycan Guard'
    created_at = (Get-Date).ToString('o')
    source_root = $SourceRoot
    models_included = (-not $SkipModels)
    file_count = $entries.Count
    total_bytes = $total
    files = $entries
}
$manifest | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $staging 'MANIFEST.json') -Encoding UTF8
$sumLines | Set-Content -LiteralPath (Join-Path $staging 'SHA256SUMS.txt') -Encoding ASCII
Write-Ok ("{0} files, {1:N1} MB" -f $entries.Count, ($total / 1MB))

if (-not $NoArchive) {
    Write-Host '-> archive'
    $zip = Join-Path $OutputDir 'LycanGuard-Setup.zip'
    if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
    if (Get-Command tar.exe -ErrorAction SilentlyContinue) {
        Push-Location $OutputDir
        try { & tar.exe -a -c -f $zip 'LycanGuard' } finally { Pop-Location }
    } else {
        Compress-Archive -Path $staging -DestinationPath $zip
    }
    if ($LASTEXITCODE -ne 0 -and $LASTEXITCODE -ne $null) { throw 'archive creation failed' }
    $zipSize = (Get-Item -LiteralPath $zip).Length
    $zipHash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash
    Write-Ok ("{0}  ({1:N1} MB)" -f $zip, ($zipSize / 1MB))
    Write-Host "  SHA256: $zipHash"
}

Write-Host 'Done. Copy the package to the target laptop and follow INSTALL-GUARD.md.' -ForegroundColor Green

# One-time setup of the Rental Logger on the safari PC.
# Completely separate from the golf-cart system: own folder, own .venv, own database, port 5050, own tunnel.
#   cd <folder>\yarkon-rental-logger
#   powershell -ExecutionPolicy Bypass -File .\deploy\setup-safari-pc.ps1
. "$PSScriptRoot\common.ps1"
$ErrorActionPreference = 'Continue'   # native tools write to stderr; don't treat that as fatal
Set-Location $Root
Write-Host '=== Rental Logger setup ===' -ForegroundColor Cyan

# 1. Python + virtual environment
if (-not (Test-Path $Py)) {
    $pyCmd = $null
    if (Get-Command py -ErrorAction SilentlyContinue) { $pyCmd = @('py', '-3') }
    elseif (Get-Command python -ErrorAction SilentlyContinue) { $pyCmd = @('python') }
    if (-not $pyCmd) { Write-Host 'ERROR: Python 3 is not installed. Install it from python.org (tick "Add to PATH") and run this again.' -ForegroundColor Red; exit 1 }
    Write-Host '1/5 Creating .venv ...'
    & $pyCmd[0] $pyCmd[1..9] -m venv $Venv
} else { Write-Host '1/5 .venv already exists' }
Write-Host '    Installing requirements ...'
& $Py -m pip install --disable-pip-version-check -q -r (Join-Path $Root 'requirements.txt')
if ($LASTEXITCODE -ne 0) { Write-Host 'ERROR: pip install failed (internet?).' -ForegroundColor Red; exit 1 }

# 2. settings
New-Item -ItemType Directory -Force $DataDir | Out-Null
if (-not (Test-Path (Join-Path $Root '.env'))) { Copy-Item (Join-Path $Root '.env.example') (Join-Path $Root '.env') }
$port = Get-Port
Write-Host "2/5 Settings OK (port $port)"
if (Test-PortInUse $port) {
    Write-Host "    WARNING: port $port is already in use. If that is not the logger itself, set another PORT in .env." -ForegroundColor Yellow
}

# 3. tests (quick, uses a temp database)
Write-Host '3/5 Running tests ...'
& $Py -m unittest -q 2>&1 | Select-Object -Last 3
if ($LASTEXITCODE -ne 0) { Write-Host 'ERROR: tests failed - stop here and send the output.' -ForegroundColor Red; exit 1 }

# 4. tunnel token (never stored in git)
$cf = Find-Cloudflared
if (-not $cf) {
    Write-Host '4/5 ERROR: cloudflared is not installed. Install it: winget install --id Cloudflare.cloudflared  then run this again.' -ForegroundColor Red
    exit 1
}
if (-not (Test-Path $TokenFile)) {
    Write-Host '4/5 Getting the tunnel token ...'
    $cfg = Join-Path $PSScriptRoot 'tunnel.yml'
    $token = $null
    if (Test-Path "$env:USERPROFILE\.cloudflared\cert.pem") {
        $token = (& $cf --config $cfg tunnel token $TunnelName 2>$null | Out-String).Trim()
    }
    if (-not $token) {
        Write-Host '    Could not fetch it automatically. Paste the tunnel token (one long line) and press Enter:'
        $token = (Read-Host).Trim()
    }
    if ($token.Length -lt 50) { Write-Host 'ERROR: that does not look like a token.' -ForegroundColor Red; exit 1 }
    [IO.File]::WriteAllText($TokenFile, $token)
    Write-Host '    Token saved to data\tunnel-token.txt'
} else { Write-Host '4/5 Tunnel token already saved' }

# 5. autostart
Write-Host '5/5 Autostart'
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if ($isAdmin) {
    & (Join-Path $PSScriptRoot 'install-autostart.ps1')
} else {
    Write-Host '    Not running as administrator, so autostart was NOT installed.' -ForegroundColor Yellow
    Write-Host '    To install it: open PowerShell as administrator and run  .\deploy\install-autostart.ps1'
    Write-Host '    Or start by hand now:  .\start.ps1'
}
Write-Host ''
Write-Host "Setup finished. Address for the phones: https://$Hostname" -ForegroundColor Green
Write-Host 'On logging days run:  .\deploy\logging-day-power.ps1 -On'

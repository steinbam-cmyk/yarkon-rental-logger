# Shared helpers for the Rental Logger scripts (English output only).
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Venv = Join-Path $Root '.venv'
$Py = Join-Path $Venv 'Scripts\python.exe'
$DataDir = Join-Path $Root 'data'
$TokenFile = Join-Path $DataDir 'tunnel-token.txt'
$LogDir = Join-Path $DataDir 'logs'
$TunnelName = 'monitoring'
$Hostname = 'monitoring.rgsafari.com'

function Get-Port {
    $port = 5050
    $envFile = Join-Path $Root '.env'
    if (Test-Path $envFile) {
        foreach ($line in Get-Content $envFile) {
            if ($line -match '^\s*PORT\s*=\s*(\d+)') { $port = [int]$Matches[1] }
        }
    }
    return $port
}

function Find-Cloudflared {
    $cmd = Get-Command cloudflared -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($p in @("${env:ProgramFiles(x86)}\cloudflared\cloudflared.exe", "$env:ProgramFiles\cloudflared\cloudflared.exe")) {
        if ($p -and (Test-Path $p)) { return $p }
    }
    return $null
}

function Test-PortInUse([int]$port) {
    $c = New-Object System.Net.Sockets.TcpClient
    try { $c.Connect('127.0.0.1', $port); return $true } catch { return $false } finally { $c.Close() }
}

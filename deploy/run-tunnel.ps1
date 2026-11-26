# Runs the Cloudflare tunnel for monitoring.rgsafari.com and restarts it if it stops.
# It passes its own config file (deploy\tunnel.yml) and token file, so it never reads
# ~/.cloudflared/config.yml (the golf-cart tunnel).
. "$PSScriptRoot\common.ps1"
$ErrorActionPreference = 'Continue'
New-Item -ItemType Directory -Force $LogDir | Out-Null
$cf = Find-Cloudflared
if (-not $cf) { Write-Host 'ERROR: cloudflared not found. Install it first (see README).'; exit 1 }
if (-not (Test-Path $TokenFile)) { Write-Host "ERROR: $TokenFile is missing. Run deploy\setup-safari-pc.ps1 first."; exit 1 }
$port = Get-Port
$cfg = Join-Path $PSScriptRoot 'tunnel.yml'
while ($true) {
    $stamp = Get-Date -Format 'yyyy-MM-dd_HHmmss'
    $out = Join-Path $LogDir "tunnel_$stamp.log"
    $err = Join-Path $LogDir "tunnel_$stamp.err.log"
    Write-Host "$(Get-Date -Format s) starting tunnel -> http://127.0.0.1:$port (log: $err)"
    $cfArgs = @('--config', "`"$cfg`"", 'tunnel', '--no-autoupdate', 'run', '--url', "http://127.0.0.1:$port",
                '--token-file', "`"$TokenFile`"")
    $p = Start-Process -FilePath $cf -ArgumentList $cfArgs -NoNewWindow -PassThru -Wait `
        -RedirectStandardOutput $out -RedirectStandardError $err
    Write-Host "$(Get-Date -Format s) tunnel stopped (exit $($p.ExitCode)), restarting in 20s"
    Start-Sleep -Seconds 20
}
